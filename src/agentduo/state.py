ACTIVE = {"preparing","building","validating","reviewing","correcting"}
TERMINAL = {"cancelled","failed","ready_for_human","needs_human"}
EDGES = {"queued":{"preparing","cancelled"}, "preparing":{"building"},
         "building":{"validating"}, "correcting":{"validating"},
         "validating":{"correcting","reviewing"},
         "reviewing":{"correcting","ready_for_human"}}


def move(task: dict, target: str):
    old = task["state"]
    if target not in EDGES.get(old,set()) and not (
            old in ACTIVE and target in TERMINAL-{"ready_for_human"}):
        raise ValueError("illegal transition")
    task["state"] = target
    task["history"].append(target)
