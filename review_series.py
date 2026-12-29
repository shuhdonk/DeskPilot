"""Which reviews belong to one piece of work. Their count and their history go on until a review finds nothing, also over messages
of the user, steps of Keep going and a restart. How many reviews may start by themselves is counted elsewhere and begins anew with
each message. Pure functions on one dict per chat."""
import reviewer

FIELD, CHAIN_MAX = "review_series", 12
_SAVED = "name", "state", "findings", "text", "unread"          # what the history of a later round is made of


def new(step=""):
    """n: the number of the last review that was started. done: of the last one that finished. last: "small" if that had small points
    only, "capped" if changes were left out because of the limit. chain: the rounds that the main model was given, with its answers.
    One is "new" until the turn begins that answers it."""
    return dict(n=0, done=0, last="", step=step, chain=[])


def turn(s, step, going, found, message):
    """The series that a turn begins with. `found`: it is given findings. `going`: Keep going works through its steps.
    `message`: a user or Keep going began it. Another step is other work, unless findings of the old one come along."""
    if message and not found and (step != s["step"] or not going and s["last"]):
        return new(step)
    if message:
        s["step"] = step
    return s


def begun(s):
    s.update(n=s["n"] + 1, last="")
    return s["n"]


def taken_back(s, many=1):
    s["n"] = max(s["done"], s["n"] - many)


def finished(s, round, reviews, waiting=False):
    """The review with this number is over. The series after it. `waiting`: the main model has not been given all findings yet."""
    if not waiting and round == s["n"] and any(map(reviewer.complete, reviews)) and not any(map(reviewer.news, reviews)):
        return new(s["step"])
    s["done"] = max(s["done"], min(round, s["n"]))
    if round == s["n"]:
        s["last"] = "small" if reviewer.small_points(reviews) else ""
    return s


def given(s, rounds):
    """The main model is given these rounds, whose findings can come from earlier work. The next review goes on after them."""
    s["chain"] = (s["chain"] + rounds)[-CHAIN_MAX:]
    s["done"] = max([s["done"], *(x["round"] for x in rounds)])
    s["n"] = max(s["n"], s["done"])
    return s["chain"]


def saved(s):
    """For the chat, or None if there is nothing to keep. A review that was never finished has used up no number."""
    if not (s["done"] or s["chain"]):
        return None
    return dict(done=s["done"], last=s["last"], step=s["step"], chain=[
        dict({k: v for k, v in x.items() if k in ("round", "answer", "new")}, reviews=[{k: r[k] for k in _SAVED} for r in x["reviews"]])
        for x in s["chain"]])


def of(chat):
    """The series that is saved in this chat. What is saved can be damaged or from another version."""
    s, was = new(), (chat or {}).get(FIELD)
    if not isinstance(was, dict):
        return s
    done = was.get("done")
    s["n"] = s["done"] = done if type(done) is int and 0 < done < 10000 else 0
    s.update({k: was[k] for k in ("last", "step") if isinstance(was.get(k), str)})
    for x in was["chain"] if isinstance(was.get("chain"), list) else ():
        if isinstance(x, dict) and type(x.get("round")) is int and isinstance(x.get("reviews"), list):
            one = dict(round=x["round"], reviews=[reviewer.known(r) for r in x["reviews"] if isinstance(r, dict)])
            if isinstance(x.get("answer"), str):
                one["answer"] = x["answer"]
            if x.get("new") is True:
                one["new"] = True
            s["chain"].append(one)
    return s
