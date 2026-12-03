"""Small, entirely synthetic native GEO-MAP v8 map for offline lessons."""
from hashlib import md5


def training_map_bytes() -> bytes:
    # Coordinates are deliberately artificial and contain no surveyed data.
    # X is northing; Y is easting. Keep clear space on the right for drawing.
    x, y = 1000, 1000
    lines = [";# EXT 5000 1000.000 1000.000 1400.000 1600.000 #ST=0 CS=9 CM=21"]

    def add(code, uid, points, fields=None, closed=True):
        lines.extend([f"*{code} 8553090  15          0", f":ID[{uid}]"])
        for key, value in (fields or {}).items():
            lines.append(f":{key}[{value}]")
        vertices = list(points)
        if closed:
            vertices.append(vertices[0])
        for a, b in vertices:
            lines.append(f"P 1   {x+a:.3f}   {y+b:.3f}")

    add("5214", "ACADEMY-OUTER", [(0, 0), (400, 0), (400, 600), (0, 600)])
    add("5214", "ACADEMY-DIVIDER", [(0, 330), (400, 330)], closed=False)
    add("5310", "ACADEMY-70A", [(35, 30), (180, 30), (175, 150), (35, 135)], {"A1": "70a"})
    add("5310", "ACADEMY-70B", [(195, 35), (365, 35), (365, 155), (195, 150)], {"A1": "70b"})
    add("5310", "ACADEMY-70C", [(35, 165), (180, 175), (180, 295), (35, 295)], {"A1": "70c"})
    add("5310", "ACADEMY-71A", [(225, 370), (365, 370), (365, 555), (225, 555)], {"A1": "71a"})
    body = ("\r\n".join(lines) + "\r\n").encode("ascii")
    header = (
        f";# Plik danych systemu GEO-MAP ver=[ 8.00]  "
        f"N=[{len(lines)+1:12d}] CHK=[{md5(body).hexdigest()}]\r\n"
    ).encode("ascii")
    return header + body
