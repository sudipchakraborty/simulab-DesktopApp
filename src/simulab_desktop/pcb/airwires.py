"""@brief Geometry for shortest connection guides between isolated electrical groups."""


def connection_guides(groups):
    """@brief Join the groups of a single net with minimum total straight-line guide length.
    @param groups Nonempty coordinate groups whose members are already mutually connected.
    @return Pairs of matching input coordinates between separate groups.
    """
    if len(groups) < 2:
        return []
    pending = {index: None for index in range(1, len(groups))}
    guides = []
    last_group = groups[0]
    while pending:
        for index, previous in pending.items():
            nearest = min(
                ((x1 - x2) ** 2 + (y1 - y2) ** 2, (x1, y1), (x2, y2))
                for x1, y1 in last_group for x2, y2 in groups[index]
            )
            if previous is None or nearest < previous:
                pending[index] = nearest
        chosen = min(pending, key=pending.__getitem__)
        _, start, finish = pending.pop(chosen)
        guides.append((start, finish))
        last_group = groups[chosen]
    return guides
