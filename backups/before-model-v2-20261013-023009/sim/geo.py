import math


def haversine(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2.0) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2.0) ** 2
    return 2.0 * r * math.asin(math.sqrt(a))


class SpatialGrid:
    def __init__(self, cell_lat=0.0045, cell_lon=0.0058):
        self.cell_lat = cell_lat
        self.cell_lon = cell_lon
        self.cells = {}

    def _key(self, lat, lon):
        return (int(math.floor(lat / self.cell_lat)), int(math.floor(lon / self.cell_lon)))

    def add(self, lat, lon, value):
        self.cells.setdefault(self._key(lat, lon), []).append((lat, lon, value))

    def _candidates(self, lat, lon, radius):
        dlat = radius / 111195.0
        dlon = radius / (111195.0 * max(0.2, math.cos(math.radians(lat))))
        k0 = self._key(lat - dlat, lon - dlon)
        k1 = self._key(lat + dlat, lon + dlon)
        for ix in range(k0[0], k1[0] + 1):
            for iy in range(k0[1], k1[1] + 1):
                for lat2, lon2, v in self.cells.get((ix, iy), ()):
                    yield v, lat2, lon2

    def within_radius(self, lat, lon, radius, values=None):
        for v, lat2, lon2 in self._candidates(lat, lon, radius):
            if values is not None and v not in values:
                continue
            if haversine(lat, lon, lat2, lon2) <= radius:
                yield v, haversine(lat, lon, lat2, lon2)

    def nearest(self, lat, lon, radius, values=None):
        best = None
        best_d = radius
        for v, lat2, lon2 in self._candidates(lat, lon, radius):
            if values is not None and v not in values:
                continue
            d = haversine(lat, lon, lat2, lon2)
            if d <= best_d:
                best_d = d
                best = v
        return best, best_d
