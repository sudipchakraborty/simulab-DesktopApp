"""@brief Rebuild routed nets affected by footprint motion without extending stale leads."""

from dataclasses import dataclass

from .native_autoroute import route_document
from .native_document import Node, parse
from .native_edits import _removed_members


@dataclass(frozen=True)
class PlacementRouting:
    """@brief Copper to rebuild after moving a footprint and preferred trace widths."""

    nets: frozenset
    retire: frozenset
    widths: dict


def plan_placement_routes(before, old_layout, footprint_id):
    """@brief Select already-routed nets touching the footprint, with locked copper kept fixed.
    @param before Native board inspection before the placement changes.
    @param old_layout Clearance index for the board's original copper.
    @param footprint_id UUID of the moving footprint.
    @return The affected nets, unlocked copper items to replace, and original widths.
    """
    design = before["design"]
    pads = [pad for pad in design["pads"] if pad.get("footprint_uuid") == footprint_id and pad["net"]]
    rows = [item for key in ("tracks", "arcs", "vias") for item in design.get(key, ())]
    locked = {item["uuid"] for item in rows if item["locked"]}
    nets = set()
    for pad in pads:
        touching = old_layout.connected_copper(pad)
        if touching & locked:
            raise ValueError("This footprint touches locked copper. Unlock that copper before moving it.")
        if touching:
            nets.add(pad["net"])
    retire = frozenset(item["uuid"] for item in rows if item["uuid"] and item["net"] in nets and not item["locked"])
    widths = {}
    for item in rows:
        if item["uuid"] in retire and "width" in item:
            net, width = item["net"], item["width"]
            widths[net] = max(width, widths.get(net, 0.))
    return PlacementRouting(frozenset(nets), retire, widths)


def reroute_placement(board, plan, project, *, time_limit=1.5):
    """@brief Replace the affected routes in a disposable candidate and keep other nets intact.
    @param board Staged PCB after repositioning the footprint.
    @param plan Original routed nets and eligible copper from plan_placement_routes.
    @param project Native board design rules and net-class settings.
    @param time_limit Local rerouting budget in seconds.
    @return Whether a clean replacement was found and applied.
    """
    # Only group membership needs its own copy. The router appends new copper and leaves every other node intact.
    candidate = Node(board.tag, (parse(item.dump()) if isinstance(item, Node) and item.tag == "group" else item
                                  for item in board.items))
    _removed_members(candidate, plan.retire, remove_items=True)
    try:
        route_document(candidate, project, time_limit=time_limit, nets=plan.nets, widths=plan.widths)
    except ValueError:
        return False
    board.items[:] = candidate.items
    return True
