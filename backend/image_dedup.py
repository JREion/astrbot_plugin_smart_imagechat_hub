import asyncio

from .common import (
    Any,
    Path,
    logger,
    AUTO_ACCEPT_REJECT_QR_KEYWORDS,
    AUTO_ACCEPT_REJECT_QR_NEGATIONS,
)


class ImageDedupMixin:
    """Local (no-API) image screening helpers for auto collection.

    Provides a lightweight perceptual hash (difference hash) used to skip
    images that are near-duplicates of existing library images, and a pure
    numpy/Pillow QR finder-pattern detector used to skip images containing a
    QR-style code. Both degrade gracefully when Pillow or numpy are missing.
    """

    def _phash(self, path: Path) -> int | None:
        """Return a 64-bit difference hash for an image, or None on failure."""
        try:
            from PIL import Image, ImageOps
            import numpy as np
        except Exception:
            return None
        try:
            img = Image.open(path)
            img = ImageOps.exif_transpose(img)
            img = img.convert("L")
            resize = getattr(Image, "Resampling", None)
            resample = (
                getattr(resize, "LANCZOS", None)
                if resize is not None
                else getattr(Image, "LANCZOS", None)
            )
            img = img.resize((9, 8), resample)
            arr = np.asarray(img, dtype=np.int16)
            if arr.size < 9 * 8:
                return None
            diff = arr[:, 1:] > arr[:, :-1]
            value = 0
            for bit in diff.ravel():
                value = (value << 1) | int(bit)
            return value
        except Exception:
            return None

    def _cached_phash(self, path: Path) -> int | None:
        try:
            stat = path.stat()
            cache_key = str(path.resolve())
            fingerprint = (
                int(stat.st_size),
                int(getattr(stat, "st_mtime_ns", int(stat.st_mtime * 1_000_000_000))),
            )
            cached = self._image_phash_cache.get(cache_key)
            if cached and cached[:2] == fingerprint:
                return cached[2]
            digest = self._phash(path)
            if digest is None:
                return None
            self._image_phash_cache[cache_key] = (*fingerprint, digest)
            return digest
        except Exception:
            return None

    @staticmethod
    def _phash_hamming(a: int, b: int) -> int:
        return (int(a) ^ int(b)).bit_count()

    def _existing_image_phashes(self) -> list[tuple[int, str]]:
        """Collect (phash, rel_path) for indexed and pooled images.

        Missing hashes are computed lazily and cached on the in-memory items.
        """
        result: list[tuple[int, str]] = []
        seen: set[str] = set()
        items: list[dict[str, Any]] = []
        images = self._index.get("images", {})
        if isinstance(images, dict):
            items.extend(item for item in images.values() if isinstance(item, dict))
        pool_images = self._collection_pool.get("images", {})
        if isinstance(pool_images, dict):
            items.extend(
                item for item in pool_images.values() if isinstance(item, dict)
            )
        for item in items:
            rel_path = self._norm_rel_path(item.get("rel_path"))
            if not rel_path or rel_path in seen:
                continue
            seen.add(rel_path)
            phash = item.get("phash")
            if not phash:
                try:
                    image_path = self._abs_plugin_data_path(rel_path)
                except ValueError:
                    continue
                if not self._is_allowed_image(image_path):
                    continue
                phash = self._cached_phash(image_path)
                if phash is not None:
                    item["phash"] = phash
            if phash:
                result.append((int(phash), rel_path))
        return result

    def _find_similar_image_rel_path(
        self,
        path: Path,
        threshold: int,
    ) -> str:
        phash = self._cached_phash(path)
        if phash is None:
            return ""
        threshold = max(0, int(threshold or 0))
        for existing_phash, rel_path in self._existing_image_phashes():
            if self._phash_hamming(phash, existing_phash) <= threshold:
                return rel_path
        return ""

    @staticmethod
    def _qr_max_streak(sorted_vals: list[int]) -> int:
        """Longest run of consecutive integers in a sorted list."""
        if not sorted_vals:
            return 0
        best = 1
        current = 1
        for idx in range(1, len(sorted_vals)):
            if sorted_vals[idx] - sorted_vals[idx - 1] == 1:
                current += 1
                best = max(best, current)
            else:
                current = 1
        return best

    def _image_contains_qr_code(self, path: Path, max_dim: int = 640) -> bool:
        """Detect a QR-style finder pattern using a pure numpy scan."""
        try:
            from PIL import Image
            import numpy as np
        except Exception:
            return False
        try:
            img = Image.open(path)
            img = img.convert("L")
            resize = getattr(Image, "Resampling", None)
            resample = (
                getattr(resize, "LANCZOS", None)
                if resize is not None
                else getattr(Image, "LANCZOS", None)
            )
            img.thumbnail((max_dim, max_dim), resample)
            arr = np.asarray(img, dtype=np.uint8)
            if arr.size < 64 or arr.ndim != 2:
                return False
            height, width = arr.shape
            threshold = (float(arr.min()) + float(arr.max())) / 2.0
            binary = arr < threshold

            def ratio_centers(line: Any) -> list[int]:
                n = len(line)
                if n < 7:
                    return []
                runs = []
                start = 0
                prev = line[0]
                for idx in range(1, n + 1):
                    if idx == n or line[idx] != prev:
                        runs.append((prev, idx - start))
                        start = idx
                        if idx < n:
                            prev = line[idx]
                centers = []
                tol = 0.45
                pos = 0
                for idx in range(len(runs) - 4):
                    a, b, c, d, e = runs[idx : idx + 5]
                    if not (a[0] and not b[0] and c[0] and not d[0] and e[0]):
                        pos += a[1]
                        continue
                    la, lb, lc, ld, le = a[1], b[1], c[1], d[1], e[1]
                    total = la + lb + lc + ld + le
                    if total <= 0:
                        pos += a[1]
                        continue
                    unit = total / 7.0
                    if (
                        abs(la - unit) <= tol * unit
                        and abs(lb - unit) <= tol * unit
                        and abs(lc - 3 * unit) <= tol * unit
                        and abs(ld - unit) <= tol * unit
                        and abs(le - unit) <= tol * unit
                    ):
                        centers.append(pos + la + lb + lc // 2)
                    pos += a[1]
                return centers

            row_hits: set[tuple[int, int]] = set()
            for r in range(height):
                for c in ratio_centers(binary[r]):
                    row_hits.add((r, c))
            col_hits: set[tuple[int, int]] = set()
            for c in range(width):
                for r in ratio_centers(binary[:, c]):
                    col_hits.add((r, c))
            if not row_hits or not col_hits:
                return False

            by_col: dict[int, list[int]] = {}
            for r, c in row_hits:
                by_col.setdefault(c, []).append(r)
            streak_cols = {
                c
                for c, rs in by_col.items()
                if self._qr_max_streak(sorted(set(rs))) >= 3
            }

            by_row: dict[int, list[int]] = {}
            for r, c in col_hits:
                by_row.setdefault(r, []).append(c)
            streak_rows = {
                r
                for r, cs in by_row.items()
                if self._qr_max_streak(sorted(set(cs))) >= 3
            }

            if not streak_cols or not streak_rows:
                return False

            count = 0
            for r, c in row_hits:
                if r in streak_rows and c in streak_cols and (r, c) in col_hits:
                    count += 1
                    if count >= 2:
                        return True
            return False
        except Exception:
            return False

    @staticmethod
    def _text_contains_qr_keyword(text: str) -> str:
        """Return the first QR-related keyword found in ``text`` (or ``""``).

        Provides a defense-in-depth check against AI responses (filter reasons,
        auto-tags) that describe an image as containing a QR/barcode code even
        when the local pixel detector misses it. Negated mentions such as
        ``没有二维码`` are ignored so ordinary captions do not match.
        """
        normalized = str(text or "").lower()
        if not normalized:
            return ""
        for keyword in AUTO_ACCEPT_REJECT_QR_KEYWORDS:
            needle = str(keyword).lower()
            index = 0
            while True:
                index = normalized.find(needle, index)
                if index < 0:
                    break
                prefix = normalized[max(0, index - 4) : index]
                negated = any(
                    str(negation) in prefix
                    for negation in AUTO_ACCEPT_REJECT_QR_NEGATIONS
                )
                if not negated:
                    return keyword
                index += max(1, len(needle))
        return ""

    async def _backfill_missing_phashes(self, save: bool = True) -> None:
        """Compute missing perceptual hashes for indexed and pooled images."""
        changed = False
        targets: list[tuple[Any, Path | None]] = []
        images = self._index.get("images", {})
        if isinstance(images, dict):
            for item in images.values():
                if not isinstance(item, dict) or item.get("phash"):
                    continue
                targets.append((item, self._safe_item_image_path(item)))
        pool_images = self._collection_pool.get("images", {})
        if isinstance(pool_images, dict):
            for item in pool_images.values():
                if not isinstance(item, dict) or item.get("phash"):
                    continue
                targets.append((item, self._safe_item_image_path(item)))
        for item, image_path in targets:
            if image_path is None:
                continue
            try:
                phash = await asyncio.to_thread(self._cached_phash, image_path)
            except Exception:
                phash = None
            if phash is not None:
                item["phash"] = phash
                changed = True
        if changed and save:
            self._save_index()
            self._save_collection_pool()

    def _safe_item_image_path(self, item: dict[str, Any]) -> Path | None:
        rel_path = self._norm_rel_path(item.get("rel_path"))
        if not rel_path:
            return None
        try:
            image_path = self._abs_plugin_data_path(rel_path)
        except ValueError:
            return None
        if not self._is_allowed_image(image_path):
            return None
        return image_path

    def _log_dedup_state(self, reason: str, image_name: str) -> None:
        logger.info(
            "astrbot_plugin_smart_imagechat_hub: auto collection filter skipped %s (%s).",
            image_name,
            reason,
        )
