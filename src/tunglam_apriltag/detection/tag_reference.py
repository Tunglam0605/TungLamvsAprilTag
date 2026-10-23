"""Immutable AprilTag codeword metadata used by the partial-bit matcher."""

from __future__ import annotations

import ctypes
import dataclasses
import threading

from pupil_apriltags import Detector

from tunglam_apriltag.detection.apriltag_detector import _close_pupil_detector
from tunglam_apriltag.detection.families import tag_family_info


@dataclasses.dataclass(frozen=True)
class ExpectedTagPattern:
    """One canonical codeword and its cell locations in AprilTag library order."""

    family: str
    tag_id: int
    expected_bits: str
    bit_coordinates: tuple[tuple[int, int], ...]
    width_at_border: int
    total_width: int
    reversed_border: bool

    @property
    def total_bits(self) -> int:
        """Return the number of data cells encoded by this family."""
        return len(self.expected_bits)

    @property
    def expected_cells(self) -> tuple[str, ...]:
        """Return explicit BLACK/WHITE labels in family bit-coordinate order."""
        return tuple("WHITE" if bit == "1" else "BLACK" for bit in self.expected_bits)

    @property
    def minimum_coordinate(self) -> int:
        """Return the family grid coordinate represented by canonical cell zero."""
        return (self.width_at_border - self.total_width) // 2


_PATTERN_CACHE: dict[tuple[str, int], ExpectedTagPattern] = {}
_CODEBOOK_CACHE: dict[str, tuple[tuple[int, ...], tuple[tuple[int, int], ...], int, int, bool]] = {}
_PATTERN_LOCK = threading.RLock()


def get_expected_pattern(family: str, tag_id: int) -> ExpectedTagPattern:
    """Read one expected pattern from bundled AprilTag family metadata.

    This does not search or decode the family. A temporary detector is created
    only on the first request for a family/ID so its C family table can be
    copied into immutable Python data; runtime frames use the cached result.
    """
    family_info = tag_family_info(family)
    if isinstance(tag_id, bool) or not isinstance(tag_id, int):
        raise ValueError("tag_id must be an integer")
    if not 0 <= tag_id <= family_info.maximum_id:
        raise ValueError(f"tag_id is outside the {family} family")
    cache_key = (family, tag_id)
    with _PATTERN_LOCK:
        cached = _PATTERN_CACHE.get(cache_key)
        if cached is not None:
            return cached
        codebook = _CODEBOOK_CACHE.get(family)
        if codebook is None:
            codebook = _load_codebook(family)
            _CODEBOOK_CACHE[family] = codebook
        codes, coordinates, width_at_border, total_width, reversed_border = codebook
        codeword = codes[tag_id]
        nbits = len(coordinates)
        # apriltag.c constructs rcode by shifting left once for every
        # bit_x/bit_y entry. Therefore index zero is the codeword MSB.
        expected_bits = "".join(
            "1" if codeword & (1 << (nbits - index - 1)) else "0"
            for index in range(nbits)
        )
        pattern = ExpectedTagPattern(
            family=family,
            tag_id=tag_id,
            expected_bits=expected_bits,
            bit_coordinates=coordinates,
            width_at_border=width_at_border,
            total_width=total_width,
            reversed_border=reversed_border,
        )
        _PATTERN_CACHE[cache_key] = pattern
        return pattern


def _load_codebook(
    family: str,
) -> tuple[tuple[int, ...], tuple[tuple[int, int], ...], int, int, bool]:
    """Copy one C family table without building its expensive quick decoder."""
    # Detector is used only as a cross-platform library loader. tag16h5 has a
    # tiny quick-decode table; the requested family is created separately and
    # never added to a detector, avoiding multi-second startup for large
    # families such as tagCircle49h12.
    detector = Detector(families="tag16h5", nthreads=1)
    family_pointer = None
    try:
        pointer_type = type(detector.tag_families["tag16h5"])
        create_family = getattr(detector.libc, f"{family}_create")
        destroy_family = getattr(detector.libc, f"{family}_destroy")
        create_family.restype = pointer_type
        destroy_family.restype = None
        family_pointer = create_family()
        if not family_pointer:
            raise RuntimeError(f"could not create AprilTag family {family}")
        metadata = family_pointer.contents
        nbits = int(metadata.nbits)
        codes = tuple(int(metadata.codes[index]) for index in range(int(metadata.ncodes)))
        coordinates = tuple(
            (
                ctypes.c_int32(metadata.bit_x[index]).value,
                ctypes.c_int32(metadata.bit_y[index]).value,
            )
            for index in range(nbits)
        )
        return (
            codes,
            coordinates,
            int(metadata.width_at_border),
            int(metadata.total_width),
            bool(metadata.reversed_border),
        )
    finally:
        if family_pointer is not None:
            destroy_family(family_pointer)
        _close_pupil_detector(detector)

