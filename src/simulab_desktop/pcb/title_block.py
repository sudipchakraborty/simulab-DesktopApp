"""@brief PCB drawing title metadata stored in the native KiCad title block."""

from dataclasses import asdict, dataclass
from pathlib import Path

from .native_document import Node, atom, load_board, quoted


_FIELDS = {"title": "title", "date": "date", "revision": "rev", "company": "company"}
_COMMENTS = {"drawn_by": "1", "notes": "2"}
_LIMITS = {"title": 160, "date": 24, "revision": 32, "company": 160, "drawn_by": 160, "notes": 320}


@dataclass(frozen=True)
class PcbTitleBlock:
    """@brief Drawing identification fields for one PCB sheet."""

    title: str = ""
    date: str = ""
    revision: str = ""
    company: str = ""
    drawn_by: str = ""
    notes: str = ""

    @property
    def populated(self) -> bool:
        """@brief Return whether to show a drawing frame when plotting this sheet."""
        return any(asdict(self).values())


def sheet_title_limits() -> dict[str, int]:
    """@brief Return input limits for the public drawing metadata fields."""
    return _LIMITS.copy()


def read_pcb_title(board: str | Path | Node) -> PcbTitleBlock:
    """@brief Read drawing information from the specified native board or parsed document."""
    document = board if isinstance(board, Node) else load_board(board)
    block = document.get("title_block")
    if block is None:
        return PcbTitleBlock()
    fields = {field: node.value(default="") if (node := block.get(tag)) else ""
              for field, tag in _FIELDS.items()}
    comments = {note.value(): note.value(1, "") for note in block.all("comment")}
    return PcbTitleBlock(**fields, **{field: comments.get(index, "") for field, index in _COMMENTS.items()})


def title_block_request(block: PcbTitleBlock) -> dict:
    """@brief Build an in-process editor request for a native title block."""
    return {"operation": "edit-title-block", **asdict(block)}


def edit_title_block(document: Node, request: dict) -> dict:
    """@brief Apply drawing metadata to a PCB draft, retaining other native title fields."""
    values = {}
    for field, limit in _LIMITS.items():
        value = request.get(field, "")
        if not isinstance(value, str) or (value and not value.isprintable()) or len(value) > limit:
            raise ValueError(f"{field.replace('_', ' ').capitalize()} must be printable and up to {limit} characters.")
        values[field] = value.strip()
    current = asdict(read_pcb_title(document))
    if values == current:
        return {"changed": False}
    block = document.get("title_block")
    if block is None:
        block = Node("title_block")
        block.leading = "\n\t"
        layers = document.get("layers")
        document.items.insert(document.items.index(layers) if layers is not None else len(document.items), block)
    for field, tag in _FIELDS.items():
        if values[field] != current[field]:
            _change_field(block, block.get(tag), tag, (), values[field])
    for field, index in _COMMENTS.items():
        if values[field] != current[field]:
            comment = next((row for row in block.all("comment") if row.value() == index), None)
            _change_field(block, comment, "comment", (atom(index),), values[field])
    if not block.items:
        document.items.remove(block)
    return {"changed": True}


def _change_field(block, row, tag, prefix, value):
    if not value:
        if row is not None:
            block.items.remove(row)
        return
    fields = (*prefix, quoted(value))
    if row is None:
        row = Node(tag, fields)
        row.leading = "\n\t\t"
        block.items.append(row)
    else:
        row.items[:] = fields
