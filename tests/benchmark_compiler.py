"""Time isolated compiler stages with synthetic assignment and support workloads.

Run with python -m tests.benchmark_compiler from the repository root.
"""

from dataclasses import replace
from timeit import repeat

from suanpan_fem.catalog.registry import CATALOG
from suanpan_fem.framework.compiler import lower, resolve

from .factories import quad4_snapshot, ref


def benchmark(size):
    base = quad4_snapshot()
    keys = tuple(map(str, range(1, size + 1)))
    cells = tuple(replace(base.mesh.cells[0], id=ref("cell", key)) for key in keys)
    assigned = replace(
        base,
        mesh=replace(base.mesh, cells=cells),
        sections=(replace(base.sections[0], cell_ids=keys),),
        materials=(replace(base.materials[0], cell_ids=keys),),
    )
    assert not resolve(assigned, CATALOG)[1]
    resolution = min(repeat(lambda: resolve(assigned, CATALOG), number=1, repeat=3))

    nodes = tuple(replace(base.mesh.nodes[0], id=ref("node", key)) for key in keys)
    supports = tuple(
        replace(base.supports[0], id=ref("support", key), node_ids=(key,)) for key in keys
    )
    supported = replace(base, mesh=replace(base.mesh, nodes=nodes), supports=supports)
    model, diagnostics = resolve(supported, CATALOG)
    assert not diagnostics
    assert not lower(model, CATALOG).diagnostics
    lowering = min(repeat(lambda: lower(model, CATALOG), number=1, repeat=3))
    print(f"{size:>6}  resolve {resolution * 1000:8.2f} ms  lower {lowering * 1000:8.2f} ms")


if __name__ == "__main__":
    for count in (1000, 4000):
        benchmark(count)
