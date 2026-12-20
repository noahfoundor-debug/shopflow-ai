"""Offline checks for the local schema subset."""
import re


def validate(value, spec):
    kinds = {"object": dict, "array": list, "string": str, "integer": int,
             "boolean": bool, "null": type(None), "number": (int, float)}
    types = spec["type"]
    assert any(isinstance(value, kinds[t]) and (type(value) != bool or t == "boolean")
               for t in ([types] if isinstance(types, str) else types)), types
    if "enum" in spec:
        assert value in spec["enum"]
    if isinstance(value, dict):
        assert len(value) >= spec.get("minProperties",0)
        assert set(spec["required"]) <= value.keys(), value.keys()
        assert spec["additionalProperties"] is True or value.keys() <= spec["properties"].keys(), value.keys()
        for key, item in value.items():
            if key in spec["properties"]:
                validate(item, spec["properties"][key])
    elif isinstance(value, list):
        assert len(value) >= spec.get("minItems", 0)
        for item in value:
            validate(item, spec["items"])
    elif isinstance(value, str):
        assert len(value) <= spec.get("maxLength", len(value))
        assert len(value) >= spec.get("minLength", 0) and re.search(spec.get("pattern", ""), value)
    elif type(value) in (int, float):
        assert spec.get("minimum", value) <= value <= spec.get("maximum", value), (value,spec)
