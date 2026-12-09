"""Consulta WFS oficiales en el servidor y convierte GML 3.2 a GeoJSON WGS84.

Las entidades se consultan al ejecutar Streamlit; no se guardan en el repositorio.
"""

from __future__ import annotations

import gzip
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path


ROOT = Path(__file__).resolve().parent
AYA_WFS = "https://gis.aya.go.cr/server/services/Web/AyA_SNIT_ASADAS/MapServer/WFSServer"
ESPH_WFS = (
    "https://dservices5.arcgis.com/0LK9hhmdAWUP4nSa/arcgis/services/"
    "WFS_Negocio_Agua_Potable_ESPH_SNIT_IGN/WFSServer"
)
SERVICES = {
    "asadas": (AYA_WFS, "EntesOperadores"),
    "esph": (ESPH_WFS, "Area_cobertura_servicios"),
}
PAGE_SIZE = 500
MAX_FEATURES = 20_000
MAX_RESPONSE_BYTES = 20_000_000
GML = "http://www.opengis.net/gml/3.2"


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _request(url: str, params: dict[str, str | int]) -> bytes:
    target = url + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(target, headers={
        "Accept": "application/xml",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/130.0.0.0 Safari/537.36",
    })
    try:
        with urllib.request.urlopen(request, timeout=25) as response:
            data = response.read(MAX_RESPONSE_BYTES + 1)
    except urllib.error.HTTPError as error:
        # Nunca incluir la URL: podría contener un token configurado en el servidor.
        raise ValueError(f"HTTP {error.code} al consultar el WFS") from error
    if len(data) > MAX_RESPONSE_BYTES:
        raise ValueError("La respuesta WFS supera el límite de tamaño")
    return data


def _xml(data: bytes) -> ET.Element:
    root = ET.fromstring(data)
    if _local(root.tag) in {"ExceptionReport", "ServiceExceptionReport"}:
        message = next((e.text for e in root.iter() if _local(e.tag) in {"ExceptionText", "ServiceException"} and e.text), "Error WFS")
        raise ValueError(message[:180])
    return root


def _type_name(capabilities: ET.Element, wanted: str) -> str:
    for feature_type in capabilities.iter():
        if _local(feature_type.tag) != "FeatureType":
            continue
        for field in feature_type:
            if _local(field.tag) == "Name" and field.text and field.text.split(":")[-1].casefold() == wanted.casefold():
                return field.text
    raise ValueError(f"No se publicó la capa {wanted} en GetCapabilities")


def _pair(first: float, second: float) -> list[float]:
    # WFS 2 / GML 3.2 con EPSG:4326 usa orden latitud, longitud.
    latitude, longitude = first, second
    if not (-87.5 <= longitude <= -82 and 5 <= latitude <= 12):
        raise ValueError("Coordenadas WFS fuera de Costa Rica o CRS inesperado")
    return [round(longitude, 8), round(latitude, 8)]


def _positions(element: ET.Element) -> list[list[float]]:
    values = [float(value) for value in (element.text or "").split()]
    dimensions = int(element.attrib.get("srsDimension", "2"))
    if dimensions not in (2, 3) or len(values) % dimensions:
        raise ValueError("Lista de coordenadas GML incompleta")
    return [_pair(values[i], values[i + 1]) for i in range(0, len(values), dimensions)]


def _polygon(element: ET.Element) -> list[list[list[float]]]:
    rings = []
    for boundary in element:
        if _local(boundary.tag) not in {"exterior", "interior"}:
            continue
        ring = next((node for node in boundary.iter() if _local(node.tag) == "LinearRing"), None)
        if ring is None:
            continue
        pos_list = next((node for node in ring if _local(node.tag) == "posList"), None)
        if pos_list is not None:
            points = _positions(pos_list)
        else:
            points = [_positions(node)[0] for node in ring if _local(node.tag) == "pos"]
        if len(points) < 4 or points[0] != points[-1]:
            raise ValueError("Anillo GML abierto o incompleto")
        rings.append(points)
    if not rings:
        raise ValueError("Polígono GML sin anillo exterior")
    return rings


def _geometry(property_node: ET.Element) -> dict:
    srs = next((node.attrib["srsName"] for node in property_node.iter() if "srsName" in node.attrib), "")
    if "4326" not in srs:
        raise ValueError(f"El WFS no devolvió EPSG:4326 ({srs or 'sin CRS'})")
    points = [node for node in property_node.iter() if _local(node.tag) == "Point"]
    if points:
        coordinates = []
        for point in points:
            pos = next((node for node in point.iter() if _local(node.tag) == "pos"), None)
            if pos is None:
                raise ValueError("Punto GML sin coordenadas")
            coordinates.append(_positions(pos)[0])
        return ({"type": "Point", "coordinates": coordinates[0]} if len(coordinates) == 1
                else {"type": "MultiPoint", "coordinates": coordinates})
    polygons = [_polygon(node) for node in property_node.iter() if _local(node.tag) == "Polygon"]
    if not polygons:
        raise ValueError("Geometría WFS sin puntos ni polígonos compatibles")
    return ({"type": "Polygon", "coordinates": polygons[0]} if len(polygons) == 1
            else {"type": "MultiPolygon", "coordinates": polygons})


def parse_features(data: bytes) -> tuple[list[dict], str | None]:
    root = _xml(data)
    features = []
    for member in root:
        if _local(member.tag) not in {"member", "featureMember"} or not len(member):
            continue
        source = member[0]
        properties = {}
        wfs_id = source.attrib.get(f"{{{GML}}}id")
        if wfs_id:
            properties["_wfs_id"] = wfs_id
        geometry = None
        for child in source:
            if any(_local(node.tag) in {"Point", "Polygon", "MultiPoint", "MultiSurface", "MultiPolygon"} for node in child.iter()):
                geometry = _geometry(child)
            else:
                properties[_local(child.tag)] = " ".join(child.itertext()).strip()
        if geometry:
            features.append({"type": "Feature", "geometry": geometry, "properties": properties})
    return features, root.attrib.get("numberMatched")


def fetch_layer(url: str, wanted: str, token: str = "") -> dict:
    common = {"SERVICE": "WFS", "VERSION": "2.0.0"}
    if token:
        common["token"] = token
    capabilities = _xml(_request(url, {**common, "REQUEST": "GetCapabilities"}))
    type_name = _type_name(capabilities, wanted)
    features = []
    seen_ids = set()
    for start in range(0, MAX_FEATURES, PAGE_SIZE):
        page, matched = parse_features(_request(url, {
            **common,
            "REQUEST": "GetFeature",
            "TYPENAMES": type_name,
            "SRSNAME": "urn:ogc:def:crs:EPSG::4326",
            "COUNT": PAGE_SIZE,
            "STARTINDEX": start,
        }))
        for feature in page:
            key = (feature["properties"].get("_wfs_id") or
                   json.dumps(feature, sort_keys=True, ensure_ascii=False))
            if key in seen_ids:
                raise ValueError("El WFS repitió una página; no se publican datos parciales")
            seen_ids.add(key)
        features.extend(page)
        if matched and matched.isdigit() and len(features) >= int(matched):
            break
        if len(page) < PAGE_SIZE:
            break
    else:
        raise ValueError("El WFS superó el límite de entidades")
    return {"type": "FeatureCollection", "features": features}


def _point_in_ring(point: list[float], ring: list[list[float]]) -> bool:
    x, y = point
    inside = False
    previous = ring[-1]
    for current in ring:
        x1, y1 = previous
        x2, y2 = current
        if (y1 > y) != (y2 > y) and x < (x2 - x1) * (y - y1) / (y2 - y1) + x1:
            inside = not inside
        previous = current
    return inside


def _point_in_geometry(point: list[float], geometry: dict) -> bool:
    polygons = (geometry["coordinates"] if geometry["type"] == "MultiPolygon"
                else [geometry["coordinates"]])
    return any(_point_in_ring(point, polygon[0]) and
               not any(_point_in_ring(point, hole) for hole in polygon[1:])
               for polygon in polygons)


def assign_districts(points: dict, districts_path: Path) -> None:
    with gzip.open(districts_path, "rt", encoding="utf-8") as source:
        districts = json.load(source)["features"]
    indexed = []
    for district in districts:
        coords = district["geometry"]["coordinates"]
        def walk(value):
            if isinstance(value[0], (int, float)):
                yield value
            else:
                for child in value:
                    yield from walk(child)
        positions = list(walk(coords))
        indexed.append((min(p[0] for p in positions), min(p[1] for p in positions),
                        max(p[0] for p in positions), max(p[1] for p in positions), district))
    for feature in points["features"]:
        if feature["geometry"]["type"] != "Point":
            continue
        point = feature["geometry"]["coordinates"]
        for west, south, east, north, district in indexed:
            if west <= point[0] <= east and south <= point[1] <= north and _point_in_geometry(point, district["geometry"]):
                feature["properties"]["_territorio"] = district["properties"]["clave"]
                break


def load_layers() -> dict:
    result = {}
    for key, (url, name) in SERVICES.items():
        try:
            token = os.environ.get("AYA_ASADAS_WFS_TOKEN", "") if key == "asadas" else ""
            collection = fetch_layer(url, name, token)
            expected = "Point" if key == "asadas" else "Polygon"
            if not collection["features"] or any(
                expected not in feature["geometry"]["type"] for feature in collection["features"]
            ):
                raise ValueError(f"La capa {name} está vacía o tiene geometrías inesperadas")
            if key == "asadas":
                assign_districts(collection, ROOT / "map" / "data" / "distritos.geojson.gz")
            result[key] = {"data": collection, "error": None,
                           "updatedAt": datetime.now(timezone.utc).isoformat()}
        except (OSError, ValueError, ET.ParseError) as error:
            result[key] = {"data": {"type": "FeatureCollection", "features": []},
                           "error": str(error)[:180], "updatedAt": None}
    return result
