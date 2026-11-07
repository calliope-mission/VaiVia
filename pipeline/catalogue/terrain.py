"""Native regional ground model download, extraction and spatial crop."""

from __future__ import annotations

import shutil
import urllib.request
import zipfile
from pathlib import Path

URL = "https://www.cartografia.servizirl.it/download/DTM5_RL.zip"


def regional_crop(out: Path, bounds: tuple) -> Path:
    import rasterio
    from rasterio.warp import transform_bounds
    from rasterio.windows import from_bounds
    from rasterio.windows import transform as window_transform

    target = out / "parco_dtm5.tif"
    if target.exists():
        return target
    archive = out / "DTM5_RL.zip"
    if not archive.exists():
        if shutil.disk_usage(out).free < 12_000_000_000:
            raise ValueError("Regional terrain extraction needs 12 GB free disk space")
        request = urllib.request.Request(
            URL, headers={"User-Agent": "VaiVia-catalogue/0.1"}
        )
        print("Downloading regional terrain archive (3 GB)", flush=True)
        with (
            urllib.request.urlopen(request, timeout=60) as response,
            archive.with_suffix(".zip.part").open("wb") as fh,
        ):
            copied = 0
            while chunk := response.read(8 * 1024 * 1024):
                fh.write(chunk)
                copied += len(chunk)
                if copied // 250_000_000 != (copied - len(chunk)) // 250_000_000:
                    print(f"terrain download {copied//1_000_000} MB", flush=True)
        archive.with_suffix(".zip.part").replace(archive)
    # Test CRC while extracting; don't mistake a partial download for a dataset.
    with zipfile.ZipFile(archive) as z:
        for name in ("DTM5_RL.img", "DTM5_RL.ige"):
            path = out / name
            info = z.getinfo(name)
            if path.exists() and path.stat().st_size == info.file_size:
                continue
            print("Extracting " + name, flush=True)
            with z.open(name) as src, path.open("wb") as dst:
                shutil.copyfileobj(src, dst, 8 * 1024 * 1024)
    with rasterio.open(out / "DTM5_RL.img") as source:
        if source.crs is None:
            raise ValueError("Regional DTM CRS is missing")
        projected = transform_bounds("EPSG:4326", source.crs, *bounds, densify_pts=21)
        window = (
            from_bounds(*projected, transform=source.transform)
            .round_offsets()
            .round_lengths()
        )
        profile = source.profile.copy()
        profile.update(
            driver="GTiff",
            width=int(window.width),
            height=int(window.height),
            transform=window_transform(window, source.transform),
            compress="deflate",
            tiled=True,
        )
        data = source.read(window=window)
        with rasterio.open(target.with_suffix(".tif.part"), "w", **profile) as dest:
            dest.write(data)
        target.with_suffix(".tif.part").replace(target)
    print("Regional DTM cropped to " + str(target), flush=True)
    return target


class TerrainSampler:
    """Bilinear ground heights from one native crop, loaded once per build.

    Bulk array sampling avoids decompressing the same PostGIS raster tile for
    every five-metre point. Missing any contributing cell remains unknown.
    """

    def __init__(self, path: Path) -> None:
        import rasterio
        from pyproj import Transformer

        with rasterio.open(path) as source:
            if source.crs is None:
                raise ValueError("terrain CRS missing")
            self.grid = source.read(1, masked=True)
            self.transform = source.transform
            self.project = Transformer.from_crs(4326, source.crs, always_xy=True)

    def sample(
        self, longitudes: list[float], latitudes: list[float]
    ) -> list[float | None]:
        import numpy as np

        x, y = self.project.transform(longitudes, latitudes)
        col, row = (~self.transform) * (np.asarray(x), np.asarray(y))
        col, row = col - 0.5, row - 0.5
        c, r = np.floor(col).astype(int), np.floor(row).astype(int)
        output = np.zeros(len(c), dtype=float)
        valid = (
            (c >= 0)
            & (r >= 0)
            & (c + 1 < self.grid.shape[1])
            & (r + 1 < self.grid.shape[0])
        )
        dc, dr = col - c, row - r
        for ox, oy, weight in (
            (0, 0, (1 - dc) * (1 - dr)),
            (1, 0, dc * (1 - dr)),
            (0, 1, (1 - dc) * dr),
            (1, 1, dc * dr),
        ):
            values = self.grid[
                np.clip(r + oy, 0, self.grid.shape[0] - 1),
                np.clip(c + ox, 0, self.grid.shape[1] - 1),
            ]
            valid &= ~np.ma.getmaskarray(values)
            output += values.filled(0) * weight
        valid &= np.isfinite(output)
        return [float(z) if ok else None for z, ok in zip(output, valid)]
