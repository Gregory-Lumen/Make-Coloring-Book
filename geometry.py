"""Public measured cut geometry API for keychains and standees."""

from geometry_support import (
    GeometryError,
    ImpossibleKeychainError,
    ImpossibleStandeeError,
    InvalidGeometryRequestError,
    MeasuredContour,
    PolygonError,
    Point,
    UnsafeHoleError,
)
from contour import ContourResult
from keychain_builder import build_keychain
from keychain_dimensions import keychain_finished_dimensions
from keychain_domain import Bounds, HoleGeometry, KeychainGeometry, KeychainRequest
from keychain_geometry import (
    MAX_KEYCHAIN_RASTER_AXIS_PIXELS,
    MAX_KEYCHAIN_RASTER_PIXELS,
    union_tab_and_body,
)
from keychain_limits import (
    A4_HEIGHT_MM,
    A4_PRINT_MARGIN_MM,
    A4_PRINTABLE_HEIGHT_MM,
    A4_PRINTABLE_WIDTH_MM,
    A4_WIDTH_MM,
    KEYCHAIN_BRIDGE_GAP_MIN_MM,
    KEYCHAIN_OUTER_MARGIN_MIN_MM,
    MAX_KEYCHAIN_HOLE_DIAMETER_MM,
    MAX_KEYCHAIN_MM,
    MAX_KEYCHAIN_SAFE_WEB_MM,
)
from standee_geometry import (
    FootGeometry,
    StandSlot,
    StandeeGeometry,
    StandeeRequest,
    build_standee,
    create_standee_geometry,
    recommend_stand_count,
)

TWO_FOOT_RECOMMENDATION_WIDTH_MM = 120.0
create_keychain_geometry = build_keychain
KeychainGeometryError = ImpossibleKeychainError
