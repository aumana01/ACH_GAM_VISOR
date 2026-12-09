#!/usr/bin/env python3
"""Comprueba la transformación GML del WFS y el filtro territorial de puntos."""

import gzip
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from wfs_layers import assign_districts, load_layers, parse_features  # noqa: E402


class WfsConversionTest(unittest.TestCase):
    def test_point_coordinates_attributes_and_district(self):
        xml = b'''<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0"
             xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:aya="urn:aya">
          <wfs:member><aya:EntesOperadores gml:id="ente.1">
            <aya:Shape><gml:Point srsName="urn:ogc:def:crs:EPSG::4326">
              <gml:pos>9.95 -84.10</gml:pos></gml:Point></aya:Shape>
            <aya:NOMBRE>ASADA ejemplo</aya:NOMBRE><aya:CODIGO>123</aya:CODIGO>
          </aya:EntesOperadores></wfs:member></wfs:FeatureCollection>'''
        features, _ = parse_features(xml)
        self.assertEqual(features[0]["geometry"], {"type": "Point", "coordinates": [-84.1, 9.95]})
        self.assertEqual(features[0]["properties"]["NOMBRE"], "ASADA ejemplo")
        districts = {"features": [{"geometry": {"type": "Polygon", "coordinates": [[
            [-84.2, 9.9], [-84.0, 9.9], [-84.0, 10.0], [-84.2, 10.0], [-84.2, 9.9],
        ]]}, "properties": {"clave": "SANJOSE|CENTRAL|EJEMPLO"}}]}
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "districts.geojson.gz"
            with gzip.open(path, "wt", encoding="utf-8") as output:
                json.dump(districts, output)
            collection = {"type": "FeatureCollection", "features": features}
            assign_districts(collection, path)
        self.assertEqual(features[0]["properties"]["_territorio"], "SANJOSE|CENTRAL|EJEMPLO")

    def test_multisurface_hole_and_all_attributes(self):
        xml = b'''<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0"
             xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:esph="urn:esph">
          <wfs:member><esph:Area_cobertura_servicios gml:id="area.1">
            <esph:Shape><gml:MultiSurface srsName="urn:ogc:def:crs:EPSG::4326">
              <gml:surfaceMember><gml:Polygon>
                <gml:exterior><gml:LinearRing><gml:posList>10 -84 10 -83.9 10.1 -83.9 10 -84</gml:posList></gml:LinearRing></gml:exterior>
                <gml:interior><gml:LinearRing><gml:posList>10.01 -83.99 10.02 -83.99 10.02 -83.98 10.01 -83.99</gml:posList></gml:LinearRing></gml:interior>
              </gml:Polygon></gml:surfaceMember>
            </gml:MultiSurface></esph:Shape>
            <esph:ACUEDUCTO>HEREDIA</esph:ACUEDUCTO><esph:ID>7</esph:ID>
          </esph:Area_cobertura_servicios></wfs:member></wfs:FeatureCollection>'''
        features, _ = parse_features(xml)
        self.assertEqual(features[0]["geometry"]["type"], "Polygon")
        self.assertEqual(len(features[0]["geometry"]["coordinates"]), 2)
        self.assertEqual(features[0]["geometry"]["coordinates"][0][0], [-84, 10])
        self.assertEqual(features[0]["properties"]["ACUEDUCTO"], "HEREDIA")
        self.assertEqual(features[0]["properties"]["ID"], "7")

    def test_one_service_failure_does_not_hide_the_other(self):
        esph = {"type": "FeatureCollection", "features": [{
            "type": "Feature", "geometry": {"type": "Polygon", "coordinates": [[
                [-84, 10], [-83.9, 10], [-83.9, 10.1], [-84, 10],
            ]]}, "properties": {"ACUEDUCTO": "HEREDIA"},
        }]}
        with patch("wfs_layers.fetch_layer", side_effect=[ValueError("HTTP 499"), esph]):
            layers = load_layers()
        self.assertEqual(layers["asadas"]["error"], "HTTP 499")
        self.assertEqual(layers["asadas"]["data"]["features"], [])
        self.assertEqual(layers["esph"]["data"]["features"], esph["features"])


if __name__ == "__main__":
    unittest.main()
