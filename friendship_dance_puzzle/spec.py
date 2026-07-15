"""Typed, deterministic contract for the Friendship Dance puzzle."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from io import TextIOBase
from typing import Any, Final


SCHEMA_VERSION: Final = 1
SPEC_VERSION: Final = "friendship-dance-2"
HOORAY: Final = "Hooray"


class DanceMove(str, Enum):
    JUMP = "jump"
    STOMP = "stomp"
    SPIN = "spin"
    FROG = "frog"
    HOORAY = "hooray"
    STRONG = "strong"
    FINISH = "finish"
    HUG = "hug"
    CLAP = "clap"


class SubjectOrientation(str, Enum):
    """Orientation is from the subject's perspective, never the viewer's."""

    FORWARD = "subject-facing-forward"
    SUBJECT_LEFT = "subject-facing-left"
    SUBJECT_RIGHT = "subject-facing-right"
    BACK = "subject-facing-away"


class BodySupport(str, Enum):
    STANDING = "standing"
    SEATED = "seated"
    EITHER = "standing-or-seated"


@dataclass(frozen=True)
class ChildProfile:
    profile_id: str
    name: str
    gender: str
    feature_description: str
    support: BodySupport = BodySupport.STANDING
    wheelchair: bool = False
    hearing_aid: bool = False


@dataclass(frozen=True)
class PoseContract:
    move: DanceMove
    body_action: str
    arm_action: str
    hand_action: str
    orientation: SubjectOrientation
    support: BodySupport
    accessibility_note: str
    exclusions: tuple[str, ...]
    lower_body_action: str = "Show the complete lower body without cropping."


@dataclass(frozen=True)
class OccurrenceMetadata:
    occurrence: int
    profile_ids: tuple[str, ...]
    orientation: SubjectOrientation
    accessibility_note: str
    lower_body_adaptation: str = "Show a complete, uncropped lower body."


@dataclass(frozen=True)
class MoveOccurrence:
    occurrence: int
    move: DanceMove
    metadata: OccurrenceMetadata


@dataclass(frozen=True)
class OccurrenceRenderingContract:
    occurrence: int
    version: str
    instruction: str


@dataclass(frozen=True)
class FriendshipDanceSpec:
    schema_version: int
    spec_version: str
    hooray: str
    profiles: tuple[ChildProfile, ...]
    poses: tuple[PoseContract, ...]
    occurrences: tuple[MoveOccurrence, ...]
    rendering_contracts: tuple[OccurrenceRenderingContract, ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "spec_version": self.spec_version,
            "hooray": self.hooray,
            "profiles": [
                {
                    "profile_id": profile.profile_id,
                    "name": profile.name,
                    "gender": profile.gender,
                    "feature_description": profile.feature_description,
                    "support": profile.support.value,
                    "wheelchair": profile.wheelchair,
                    "hearing_aid": profile.hearing_aid,
                }
                for profile in self.profiles
            ],
            "poses": [
                {
                    "move": pose.move.value,
                    "body_action": pose.body_action,
                    "arm_action": pose.arm_action,
                    "hand_action": pose.hand_action,
                    "orientation": pose.orientation.value,
                    "support": pose.support.value,
                    "accessibility_note": pose.accessibility_note,
                    "exclusions": list(pose.exclusions),
                    "lower_body_action": pose.lower_body_action,
                }
                for pose in self.poses
            ],
            "occurrences": [
                {
                    "occurrence": occurrence.occurrence,
                    "move": occurrence.move.value,
                    "metadata": {
                        "occurrence": occurrence.metadata.occurrence,
                        "profile_ids": list(occurrence.metadata.profile_ids),
                        "orientation": occurrence.metadata.orientation.value,
                        "accessibility_note": occurrence.metadata.accessibility_note,
                        "lower_body_adaptation": occurrence.metadata.lower_body_adaptation,
                    },
                }
                for occurrence in self.occurrences
            ],
            "rendering_contracts": [
                {
                    "occurrence": contract.occurrence,
                    "version": contract.version,
                    "instruction": contract.instruction,
                }
                for contract in self.rendering_contracts
            ],
        }


# This is intentionally data, rather than a generated sequence. Consumers may
# safely use it to number pages and to reject reordered or missing occurrences.
MOVE_ORDER: Final[tuple[DanceMove, ...]] = (
    DanceMove.STOMP,
    DanceMove.CLAP,
    DanceMove.STRONG,
    DanceMove.FROG,
    DanceMove.JUMP,
    DanceMove.HOORAY,
    DanceMove.SPIN,
    DanceMove.CLAP,
    DanceMove.SPIN,
    DanceMove.STRONG,
    DanceMove.HUG,
    DanceMove.CLAP,
    DanceMove.STOMP,
    DanceMove.HUG,
    DanceMove.FINISH,
)


POSE_CONTRACTS: Final[tuple[PoseContract, ...]] = (
    PoseContract(
        DanceMove.JUMP,
        "unmistakably airborne with both feet off the ground and knees bent",
        "arms sweep energetically upward and outward",
        "open hands reach through the jump",
        SubjectOrientation.FORWARD,
        BodySupport.STANDING,
        "Use a joyful airborne pose with visibly engaged joints and torso.",
        ("no grounded pose", "no static or neutral presentation"),
        "Show the complete human figure from head through both feet with a comfortable white margin.",
    ),
    PoseContract(
        DanceMove.STOMP,
        "dynamic standing weight shift with one foot planted and the other lifted and coming down in a stomp",
        "arms counterbalance the downward action",
        "hands stay open with small outline impact marks near the stomping foot",
        SubjectOrientation.FORWARD,
        BodySupport.STANDING,
        "Show bent knees and an engaged torso so the stomp reads as active movement.",
        ("no static two-foot stance", "no side-facing pose"),
        "Show the complete human figure from head through both feet with a comfortable white margin.",
    ),
    PoseContract(
        DanceMove.SPIN,
        "active pivot and twist with torso and hips turning, one foot pivoting and the other sweeping",
        "arms extend dynamically for the turn",
        "open hands follow the spin with a few curved outline motion lines",
        SubjectOrientation.SUBJECT_RIGHT,
        BodySupport.STANDING,
        "Show asymmetric weight and a lively twist rather than a still pose.",
        ("no static upright pose", "no wheelchair or chair"),
        "Show the complete human figure from head through both feet with a comfortable white margin.",
    ),
    PoseContract(
        DanceMove.FROG,
        "one human child in a deep low frog-like crouch with knees wide, hips low, hands near the floor, ready to spring",
        "arms reach forward near the floor with elbows engaged",
        "open hands show readiness to spring",
        SubjectOrientation.FORWARD,
        BodySupport.STANDING,
        "Keep the crouch energetic and human, with the whole body visibly engaged.",
        (
            "no frog, animal, mascot, toy, prop, costume, or second figure",
            "no hands touching the floor",
            "no side-facing pose",
        ),
        "Show the complete human figure from head through both feet with a comfortable white margin.",
    ),
    PoseContract(
        DanceMove.HOORAY,
        "standing upright with legs apart and both feet planted visibly",
        "both arms reach high in a clear energetic Y",
        "open hands celebrate with a lively expression",
        SubjectOrientation.FORWARD,
        BodySupport.STANDING,
        "Keep the torso upright and joyful, never seated, kneeling, or crouching.",
        ("no seated pose", "no kneeling pose", "no crouching pose"),
        "Show the complete human figure from head through both feet with a comfortable white margin.",
    ),
    PoseContract(
        DanceMove.STRONG,
        "dynamic wide planted stance with engaged torso and chest",
        "subject-right arm bends upward and subject-left arm bends downward in a clear strongman pose",
        "visible relaxed fists reinforce the asymmetrical strength pose",
        SubjectOrientation.FORWARD,
        BodySupport.STANDING,
        "Use an energetic, confident weight shift rather than a neutral stance.",
        ("no seated pose", "no symmetrical arm pose"),
        "Show the complete human figure from head through both feet with a comfortable white margin.",
    ),
    PoseContract(
        DanceMove.FINISH,
        "energetic diagonal dab with torso leaning and legs in an active stance",
        "subject-right arm extends diagonally while subject-left arm bends across the face",
        "relaxed fingers follow the strong diagonal action",
        SubjectOrientation.FORWARD,
        BodySupport.STANDING,
        "Keep the face tucked into the bent left arm and the body visibly in motion.",
        ("no neutral upright pose", "no face outside the bent left arm"),
        "Show the complete human figure from head through both feet with a comfortable white margin.",
    ),
    PoseContract(
        DanceMove.HUG,
        "standing full-body self-hug with a warm engaged posture and slight weight shift",
        "both arms visibly cross around the child's own shoulders and upper torso",
        "hands rest on opposite upper arms",
        SubjectOrientation.FORWARD,
        BodySupport.STANDING,
        "Keep both feet visible and the self-hug clearly active rather than cropped.",
        ("no seated pose", "no second figure", "no cropped lower body"),
        "Show the complete human figure from head through both feet with a comfortable white margin.",
    ),
    PoseContract(
        DanceMove.CLAP,
        "standing full-body active clap with a lively stance and engaged torso",
        "elbows bend actively at the front midline",
        "palms visibly meet at chest height with small outline clap accent marks",
        SubjectOrientation.FORWARD,
        BodySupport.STANDING,
        "Keep both feet visible and the clap clearly in progress.",
        ("no seated pose", "no separated palms", "no cropped lower body"),
        "Show the complete human figure from head through both feet with a comfortable white margin.",
    ),
)


CHILD_PROFILES: Final[tuple[ChildProfile, ...]] = (
    ChildProfile("child-01", "Ari", "girl", "short tightly coiled hair, rounded face, striped T-shirt and shorts"),
    ChildProfile("child-02", "Bea", "boy", "light brown skin, straight black bob"),
    ChildProfile("child-03", "Casey", "girl", "freckled fair skin, auburn curls"),
    ChildProfile("child-04", "Dev", "boy", "close-cropped hair, rounded face, T-shirt and sneakers"),
    ChildProfile("child-05", "Eli", "girl", "tan skin, long dark braid"),
    ChildProfile("child-06", "Fin", "boy", "round glasses, wavy hair, oval face, T-shirt and trousers"),
    ChildProfile("child-07", "Gia", "girl", "shoulder-length curls, heart-shaped face, simple T-shirt and skirt"),
    ChildProfile("child-08", "Hana", "boy", "pale skin, straight sandy hair"),
    ChildProfile("child-09", "Ira", "girl", "two puff ponytails, round face, T-shirt and leggings"),
    ChildProfile("child-10", "Jules", "boy", "olive skin, thick dark waves"),
    ChildProfile("child-11", "Kai", "girl", "short locs, oval face, T-shirt and shorts"),
    ChildProfile("child-12", "Lee", "boy", "fair skin, soft red curls"),
    ChildProfile("child-13", "Mina", "girl", "long black braid, oval face, clearly visible hearing aid",
                 hearing_aid=True),
    ChildProfile("child-14", "Noor", "boy", "short twists, rounded face, T-shirt and trousers"),
    ChildProfile("child-15", "Owen", "boy", "wavy brown hair, gentle face, hoodie and trousers",
                 support=BodySupport.SEATED, wheelchair=True),
)


OUTLINE_SKIN_RENDERING = (
    "Preserve the child's identity through respectful outline-visible hair texture and style, "
    "facial structure and features, body proportions, and ordinary clothing details; never "
    "stereotype or use costume as ethnicity. All exposed skin on the face, neck, arms, hands, "
    "and legs must remain white unfilled paper bounded by clean outlines. Never use solid-black "
    "skin, dark skin fill, a silhouette, large filled face or limb regions, grayscale, or hatching."
)

OCCURRENCE_RENDERING_CONTRACTS: Final[tuple[OccurrenceRenderingContract, ...]] = (
    OccurrenceRenderingContract(
        1,
        "outline-skin-v1",
        f"Exactly one human child total. {OUTLINE_SKIN_RENDERING}",
    ),
    OccurrenceRenderingContract(
        2,
        "outline-skin-v1",
        "Exactly one human child total. Replace the reference child's identity; never add a "
        "second child, comparison figure, helper, reflection, or duplicate body. Keep the "
        "hearing aid clearly visible and preserve the active full-body clap pose. "
        f"{OUTLINE_SKIN_RENDERING}",
    ),
    OccurrenceRenderingContract(
        3,
        "outline-skin-v1",
        "Exactly one child total, seated in exactly one fully visible wheelchair. Transform or "
        "replace the reference child rather than adding a wheelchair child beside it. Never add "
        "a standing child, helper, duplicate, or second figure. Preserve the subject-right arm "
        "up and subject-left arm down strong pose. "
        f"{OUTLINE_SKIN_RENDERING}",
    ),
    OccurrenceRenderingContract(
        4,
        "outline-skin-v1",
        f"Exactly one human child total. {OUTLINE_SKIN_RENDERING}",
    ),
    OccurrenceRenderingContract(
        6,
        "outline-skin-v1",
        f"Exactly one human child total. {OUTLINE_SKIN_RENDERING}",
    ),
    OccurrenceRenderingContract(
        7,
        "outline-skin-v1",
        f"Exactly one human child total. {OUTLINE_SKIN_RENDERING}",
    ),
    OccurrenceRenderingContract(
        9,
        "outline-skin-v1",
        f"Exactly one human child total. {OUTLINE_SKIN_RENDERING}",
    ),
    OccurrenceRenderingContract(
        11,
        "outline-skin-v1",
        f"Exactly one human child total. {OUTLINE_SKIN_RENDERING}",
    ),
    OccurrenceRenderingContract(
        14,
        "outline-skin-v1",
        f"Exactly one human child total. {OUTLINE_SKIN_RENDERING}",
    ),
)


def _make_occurrences() -> tuple[MoveOccurrence, ...]:
    profiles = tuple(profile.profile_id for profile in CHILD_PROFILES)
    assignments = list(profiles)
    wheelchair_index = MOVE_ORDER.index(DanceMove.STRONG)
    hearing_aid_index = MOVE_ORDER.index(DanceMove.CLAP)
    wheelchair_profile_index = profiles.index("child-15")
    hearing_aid_profile_index = profiles.index("child-13")
    assignments[wheelchair_index], assignments[wheelchair_profile_index] = (
        assignments[wheelchair_profile_index],
        assignments[wheelchair_index],
    )
    assignments[hearing_aid_index], assignments[hearing_aid_profile_index] = (
        assignments[hearing_aid_profile_index],
        assignments[hearing_aid_index],
    )
    result: list[MoveOccurrence] = []
    for number, move in enumerate(MOVE_ORDER, 1):
        selected = (assignments[number - 1],)
        note = "Accessible seated or standing variation."
        lower_body = "Show the complete lower body without cropping."
        if number - 1 == wheelchair_index:
            selected = ("child-15",)
            note = "Child-15 uses the wheelchair-accessible seated Strong variation."
            lower_body = "Fully visible wheelchair with the seated lower body explicitly adapted."
        if number - 1 == hearing_aid_index:
            selected = ("child-13",)
            note = "Child-13 wears a hearing aid; keep the Clap hands away from it."
        if move is DanceMove.SPIN and number == 7:
            lower_body = "Show the complete lower body or mobility support through the spin."
        metadata = OccurrenceMetadata(
            number,
            selected,
            POSE_CONTRACTS[[pose.move for pose in POSE_CONTRACTS].index(move)].orientation,
            note,
            lower_body,
        )
        result.append(MoveOccurrence(number, move, metadata))
    return tuple(result)


def build_spec() -> FriendshipDanceSpec:
    """Return the single canonical Friendship Dance specification."""

    return FriendshipDanceSpec(
        SCHEMA_VERSION, SPEC_VERSION, HOORAY, CHILD_PROFILES, POSE_CONTRACTS,
        _make_occurrences(), OCCURRENCE_RENDERING_CONTRACTS,
    )


def validate_spec(spec: FriendshipDanceSpec) -> None:
    if spec.schema_version != SCHEMA_VERSION or spec.spec_version != SPEC_VERSION:
        raise ValueError("unsupported Friendship Dance schema or version")
    if spec.hooray != HOORAY:
        raise ValueError("the printed celebration must be exactly Hooray!")
    if len(spec.profiles) != 15 or len(spec.poses) != 9 or len(spec.occurrences) != 15:
        raise ValueError("Friendship Dance requires 15 profiles, 9 poses, and 15 occurrences")
    expected_rendering_contracts = {1, 2, 3, 4, 6, 7, 9, 11, 14}
    if (
        len(spec.rendering_contracts) != len(expected_rendering_contracts)
        or {item.occurrence for item in spec.rendering_contracts} != expected_rendering_contracts
    ):
        raise ValueError("rendering contracts must cover the rejected occurrence set")
    if any(not item.version or not item.instruction for item in spec.rendering_contracts):
        raise ValueError("rendering contracts require a version and instruction")
    if tuple(item.move for item in spec.occurrences) != MOVE_ORDER:
        raise ValueError("occurrence move order is not the canonical order")
    if tuple(item.occurrence for item in spec.occurrences) != tuple(range(1, 16)):
        raise ValueError("occurrences must be numbered one through fifteen")
    if len({item.profile_id for item in spec.profiles}) != 15:
        raise ValueError("child profile identifiers must be unique")
    if sum(item.gender == "girl" for item in spec.profiles) not in (7, 8):
        raise ValueError("profiles must have a balanced girl/boy split")
    if sum(item.gender == "boy" for item in spec.profiles) not in (7, 8):
        raise ValueError("profiles must have a balanced girl/boy split")
    if len(spec.poses) != len({item.move for item in spec.poses}) or {
        item.move for item in spec.poses
    } != set(DanceMove):
        raise ValueError("each dance move requires exactly one pose contract")
    profile_ids = {item.profile_id for item in spec.profiles}
    if any(item.wheelchair and item.support is not BodySupport.SEATED for item in spec.profiles):
        raise ValueError("wheelchair profiles must provide a seated variation")
    for occurrence in spec.occurrences:
        if occurrence.metadata.occurrence != occurrence.occurrence:
            raise ValueError("occurrence metadata numbering does not match its occurrence")
        if not occurrence.metadata.profile_ids:
            raise ValueError("each occurrence needs a subject profile")
        if not set(occurrence.metadata.profile_ids) <= profile_ids:
            raise ValueError("occurrence references an unknown child profile")
        if not isinstance(occurrence.metadata.orientation, SubjectOrientation):
            raise ValueError("occurrence orientation is not subject-relative")
        if occurrence.move not in {pose.move for pose in spec.poses}:
            raise ValueError("occurrence has no matching pose contract")
    if {
        profile_id
        for occurrence in spec.occurrences
        for profile_id in occurrence.metadata.profile_ids
    } != profile_ids:
        raise ValueError("each of the 15 occurrences must use a different child")
    wheelchair = {item.profile_id for item in spec.profiles if item.wheelchair}
    hearing = {item.profile_id for item in spec.profiles if item.hearing_aid}
    if not any(item.move is DanceMove.STRONG and wheelchair.intersection(item.metadata.profile_ids)
               for item in spec.occurrences):
        raise ValueError("a wheelchair user must have a Strong occurrence")
    if not any(item.move is DanceMove.CLAP and hearing.intersection(item.metadata.profile_ids)
               for item in spec.occurrences):
        raise ValueError("a hearing-aid user must have a Clap occurrence")


def print_hooray(stream: TextIOBase | None = None) -> None:
    """Print the stable, user-visible completion marker."""

    import sys
    (stream or sys.stdout).write(HOORAY + "\n")


def move_label(move: DanceMove) -> str:
    """Return the exact printed label for a move."""

    return move.value.capitalize()


def serialize_spec(spec: FriendshipDanceSpec | None = None) -> str:
    from .artifact_io import canonical_json
    value = spec or build_spec()
    validate_spec(value)
    return canonical_json(value.as_dict())


def spec_digest(spec: FriendshipDanceSpec | None = None) -> str:
    from .artifact_io import sha256_text
    return sha256_text(serialize_spec(spec))


def canonical_spec_slice_digest(spec: FriendshipDanceSpec | None = None) -> str:
    from .artifact_io import canonical_json, sha256_text

    value = spec or build_spec()
    validate_spec(value)
    return sha256_text(canonical_json({"poses": value.as_dict()["poses"]}))


def occurrence_rendering_contract(
    spec: FriendshipDanceSpec, occurrence: MoveOccurrence
) -> OccurrenceRenderingContract | None:
    return next(
        (item for item in spec.rendering_contracts if item.occurrence == occurrence.occurrence),
        None,
    )


def occurrence_spec_slice_digest(
    spec: FriendshipDanceSpec, occurrence: MoveOccurrence
) -> str:
    from .artifact_io import canonical_json, sha256_text

    profiles = {item.profile_id: item for item in spec.profiles}
    selected = [profiles[item] for item in occurrence.metadata.profile_ids]
    contract = occurrence_rendering_contract(spec, occurrence)
    value = {
        "occurrence": {
            "occurrence": occurrence.occurrence,
            "move": occurrence.move.value,
            "metadata": {
                "profile_ids": list(occurrence.metadata.profile_ids),
                "orientation": occurrence.metadata.orientation.value,
                "accessibility_note": occurrence.metadata.accessibility_note,
                "lower_body_adaptation": occurrence.metadata.lower_body_adaptation,
            },
        },
        "profiles": [
            {
                "profile_id": profile.profile_id,
                "name": profile.name,
                "gender": profile.gender,
                "feature_description": profile.feature_description,
                "support": profile.support.value,
                "wheelchair": profile.wheelchair,
                "hearing_aid": profile.hearing_aid,
            }
            for profile in selected
        ],
        "rendering_contract": None if contract is None else {
            "version": contract.version,
            "instruction": contract.instruction,
        },
    }
    return sha256_text(canonical_json(value))


DanceMoveName = DanceMove
Move = DanceMove
Orientation = SubjectOrientation
Pose = PoseContract
Child = ChildProfile
OccurrenceContract = OccurrenceRenderingContract
POSES = POSE_CONTRACTS
PROFILES = CHILD_PROFILES
OCCURRENCES = build_spec().occurrences
FULL_DANCE = MOVE_ORDER
FULL_DANCE_ORDER = MOVE_ORDER
POSE_CONTRACTS_BY_MOVE = {pose.move: pose for pose in POSE_CONTRACTS}
