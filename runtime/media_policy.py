"""Conservative read-only projection of independent IPP snapshots."""

from prepare_protocol import KNOWN_MEDIA, MEDIA_CHOICES


def defaults(queue, physical):
    result = {"media_default": None, "sides_default": None}
    for key, allowed in MEDIA_CHOICES.items():
        lists = [snapshot.get(f"{key}-supported", []) for snapshot in (queue, physical)]
        if all(0 < len(values) <= 256 for values in lists):
            result[key] = sorted(allowed.intersection(*lists))
    for name, allowed in (("media", KNOWN_MEDIA), ("sides", {"one-sided"})):
        values = []
        for snapshot in (queue, physical):
            default = snapshot.get(f"{name}-default", [])
            supported = snapshot.get(f"{name}-supported", [])
            if (len(default) != 1 or len(supported) > 256
                    or default[0] not in allowed or default[0] not in supported):
                break
            values.append(default[0])
        if len(values) == 2 and values[0] == values[1]:
            result[f"{name}_default"] = values[0]
    return result
