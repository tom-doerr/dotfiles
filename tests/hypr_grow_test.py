"""hypr-grow against a model of Hyprland 0.52's dwindle layout (DwindleLayout.cpp:
recalcSizePosRecursive, resizeActiveWindow with CORNER_NONE + smart_resizing)."""
import importlib.machinery
import importlib.util
import random
import sys
from pathlib import Path

import pytest

sys.dont_write_bytecode = True  # no hypr/__pycache__
path = str(Path(__file__).parent.parent / "hypr/hypr-grow")
spec = importlib.util.spec_from_loader("hypr_grow", importlib.machinery.SourceFileLoader("hypr_grow", path))
hg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(hg)

PAD = 12  # gaps + border on each side


class Node:
    def __init__(self, top=None, ratio=1.0, kids=(), name=None):
        self.top, self.ratio, self.kids, self.name, self.parent, self.box = top, ratio, kids, name, None, None
        for k in kids:
            k.parent = self

    def layout(self, box):
        self.box = box
        if not self.kids:
            return
        x, y, w, h = box
        a, b = self.kids
        if self.top:
            f = h / 2 * self.ratio
            a.layout((x, y, w, f)), b.layout((x, y + f, w, h - f))
        else:
            f = w / 2 * self.ratio
            a.layout((x, y, f, h)), b.layout((x + f, y, w - f, h))

    def leaves(self):
        return [self] if not self.kids else [n for k in self.kids for n in k.leaves()]


class Sim:
    """Answers hypr-grow's batches."""

    def __init__(self, root, focus, box=(0, 0, 1728, 3072)):
        self.root, self.focus, self.sent = root, focus, []
        root.layout(box)
        self.by = {n.name: n for n in root.leaves()}

    def rect(self, n):
        x, y, w, h = n.box
        l, t, r, b = round(x + PAD), round(y + PAD), round(x + w - PAD), round(y + h - PAD)
        return [l, t], [r - l, b - t]

    def clients(self):
        out = []
        for n in self.by.values():
            at, size = self.rect(n)
            out.append({"address": n.name, "at": at, "size": size, "workspace": {"id": 1}, "mapped": True,
                        "hidden": False, "floating": False, "pseudo": False, "fullscreen": 0,
                        "focusHistoryID": 0 if n.name == self.focus else 1})
        return out

    def rects(self):
        return {c["address"]: (c["at"], c["size"]) for c in self.clients()}

    def __call__(self, commands):
        out = []
        for c in commands:
            if c == "j/clients":
                out.append(self.clients())
                continue
            word, what, rest = c.split(" ", 2)
            assert (word, what) == ("dispatch", "resizewindowpixel")  # nothing else is ever sent
            self.sent.append(c)
            delta, name = rest.split(",address:")
            d = [int(v) for v in delta.split()]
            n = self.by[name]
            size = self.rect(n)[1]
            assert size[0] + d[0] >= 1 and size[1] + d[1] >= 1, "Invalid size provided"
            for axis in (0, 1):
                p = n.parent
                while p and p.top != bool(axis):
                    p = p.parent
                if p:
                    p.ratio = min(max(p.ratio + d[axis] * 2 / p.box[2 + axis], 0.1), 1.9)
                    p.layout(p.box)
        return out


def stack(names, top=True):
    """The usual dwindle chain: V(1, V(2, V(3, ...)))."""
    if len(names) == 1:
        return Node(name=names[0])
    return Node(top, 2 / len(names), (Node(name=names[0]), stack(names[1:], top)))


def edges(r, axis=1):
    return r[0][axis], r[0][axis] + r[1][axis]


def test_middle_window_grows_up_and_down():
    sim = Sim(stack(list("abcde")), "c")
    before = sim.rects()
    hg.main(["y", "200"], sim)
    after = sim.rects()
    (t0, b0), (t1, b1) = edges(before["c"]), edges(after["c"])
    assert t0 - t1 > 60 and b1 - b0 > 60
    assert abs((b1 - t1) - (b0 - t0) - 200) <= 4
    assert all(after[n][1][1] < before[n][1][1] for n in "abde")


def test_last_window_of_the_chain_grows_past_its_nearest_split():
    sim = Sim(stack(list("abcde")), "e")
    for _ in range(40):
        hg.main(["y", "200"], sim)
    after = sim.rects()
    assert after["e"][1][1] > 2300
    assert min(after[n][1][1] for n in "abcd") >= hg.MIN - 4


def test_shrink_undoes_grow():
    sim = Sim(stack(list("abcde")), "c")
    before = sim.rects()
    for _ in range(5):
        hg.main(["y", "100"], sim)
    for _ in range(5):
        hg.main(["y", "-100"], sim)
    after = sim.rects()
    assert all(abs(u - v) <= 8 for n in before for u, v in zip(edges(before[n]), edges(after[n])))


def test_other_columns_and_the_other_axis_stay():
    root = Node(False, 1.0, (stack(list("abc")), stack(list("xyz"))))
    sim = Sim(root, "b")
    before = sim.rects()
    hg.main(["y", "150"], sim)
    after = sim.rects()
    for n in "xyz":
        assert after[n] == before[n]
    for n in "abc":
        assert edges(after[n], 0) == edges(before[n], 0)


def test_alone_on_the_workspace_sends_only_nothing():
    sim = Sim(Node(name="a"), "a")
    before = sim.rects()
    hg.main(["y", "100"], sim)
    assert sim.rects() == before


def random_tree(rng, names):
    if len(names) == 1:
        return Node(name=names[0])
    cut = rng.randint(1, len(names) - 1)
    return Node(rng.random() < 0.65, rng.uniform(0.6, 1.4),
                (random_tree(rng, names[:cut]), random_tree(rng, names[cut:])))


@pytest.mark.parametrize("seed", range(3000))
def test_random_layouts(seed):
    rng = random.Random(seed)
    names = [f"w{i}" for i in range(rng.randint(2, 16))]
    focus, axis = rng.choice(names), rng.choice((0, 1))
    sim = Sim(random_tree(rng, names), focus)
    start = sim.rects()
    if min(min(r[1]) for r in start.values()) < 30:
        pytest.skip("smaller than anything on a real screen")
    # measuring changes nothing
    cells, splits = hg.measure(sim.clients(), 1, axis, sim)
    now = sim.rects()
    assert all(abs(u - v) <= 2 for n in names for u, v in zip(edges(start[n], axis), edges(now[n], axis)))
    grow = rng.choice((40, 100, 400, 3000))
    steps = hg.plan(cells, splits, focus, axis, grow)
    hg.main(["xy"[axis], str(grow)], sim)
    after = sim.rects()
    own0, own1 = start[focus][1][axis], after[focus][1][axis]
    assert own1 >= own0 - 4, "a grow never shrinks"
    assert own1 <= own0 + grow + 6
    for n in names:
        if n != focus:  # a neighbour never falls below MIN because of us
            assert after[n][1][axis] >= min(start[n][1][axis], hg.MIN) - 6
        assert all(abs(u - v) <= 2 for u, v in zip(edges(start[n], 1 - axis), edges(after[n], 1 - axis)))
    # --trial's undo puts everything back
    if steps:
        sim([hg.resize(*s) for s in hg.undo(steps, cells, splits)])
        back = sim.rects()
        assert all(abs(u - v) <= 6 for n in names for u, v in zip(edges(start[n], axis), edges(back[n], axis)))
