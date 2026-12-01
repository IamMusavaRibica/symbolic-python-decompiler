"""Structural facts about an instruction graph: dominators, post-dominators and natural loops."""
from __future__ import annotations

from typing import Dict, List, Optional, Set

import networkx

from decompiler.graph.builder import CodeGraph
from decompiler.graph.node import InstructionNode


class Loop:
    """A natural loop: ``header`` dominates every node of ``nodes``."""

    def __init__(self, header: InstructionNode):
        self.header = header
        self.nodes: Set[InstructionNode] = {header}
        #: sources of the back edges
        self.latches: List[InstructionNode] = []

    def __contains__(self, node: InstructionNode) -> bool:
        return node in self.nodes

    def __repr__(self):
        return f'Loop({self.header!r}, {len(self.nodes)} nodes)'


class DominatorTree:
    """A dominator tree with O(1) ancestry queries (Euler tour)."""

    def __init__(self, idom: Dict[object, object], root):
        self.idom = idom
        children: Dict[object, List[object]] = {n: [] for n in idom}
        for node, parent in idom.items():
            if node is not parent:
                children[parent].append(node)
        self._tin: Dict[object, int] = {}
        self._tout: Dict[object, int] = {}
        clock = 0
        stack = [(root, iter(children[root]))]
        self._tin[root] = clock
        while stack:
            node, it = stack[-1]
            child = next(it, None)
            if child is None:
                clock += 1
                self._tout[node] = clock
                stack.pop()
            else:
                clock += 1
                self._tin[child] = clock
                stack.append((child, iter(children[child])))

    def __contains__(self, node) -> bool:
        return node in self._tin

    def is_ancestor(self, a, b) -> bool:
        """``a`` is ``b`` or an ancestor of it in the tree."""
        return self._tin[a] <= self._tin[b] and self._tout[b] <= self._tout[a]


#: the virtual exit every terminator leads to in the reversed graph (post-dominators)
EXIT = '*EXIT'


class GraphAnalysis:
    def __init__(self, graph: CodeGraph):
        self.graph = graph
        self._dom = DominatorTree(networkx.immediate_dominators(graph.nx, graph.entry), graph.entry)
        self.idom: Dict[InstructionNode, InstructionNode] = self._dom.idom
        self.loops: Dict[InstructionNode, Loop] = self._find_loops()
        self._pdom = self._post_dominators()
        #: immediate post-dominator of every node (EXIT for the terminators and the entry's root)
        self.ipdom: Dict[InstructionNode, object] = self._pdom.idom

    def dominates(self, a: InstructionNode, b: InstructionNode) -> bool:
        """True when every path from the entry to ``b`` goes through ``a`` (a node dominates itself)."""
        return self._dom.is_ancestor(a, b)

    def postdominates(self, a: InstructionNode, b: InstructionNode) -> bool:
        """True when every path from ``b`` to the end of the code goes through ``a`` (a node
        post-dominates itself).  Code inside an endless loop is taken to end at the loop's header."""
        return self._pdom.is_ancestor(a, b)

    def _post_dominators(self) -> DominatorTree:
        """Dominators of the reversed graph, rooted at a virtual exit that every terminator leads to.
        An endless loop (no path to any terminator) gets its header attached to the exit, so its
        body is still structured; what nothing reaches at all is attached as well."""
        rev = networkx.DiGraph()
        rev.add_node(EXIT)
        for node in self.graph.nodes:
            rev.add_node(node)
            successors = list(node.successors())
            if not successors:
                rev.add_edge(EXIT, node)
            for _, succ in successors:
                rev.add_edge(succ, node)
        while True:
            unreachable = set(self.graph.nodes) - networkx.descendants(rev, EXIT)
            if not unreachable:
                break
            headers = [n for n in unreachable if n in self.loops]
            if headers:
                # one loop at a time, the one furthest downstream (an endless loop that other
                # endless loops lead to is where their code ends up)
                downstream = {h: len(networkx.descendants(self.graph.nx, h) & unreachable) for h in headers}
                rev.add_edge(EXIT, min(headers, key=lambda h: (downstream[h], h.offset)))
            else:
                for node in unreachable:
                    rev.add_edge(EXIT, node)
        return DominatorTree(networkx.immediate_dominators(rev, EXIT), EXIT)

    def _find_loops(self) -> Dict[InstructionNode, Loop]:
        loops: Dict[InstructionNode, Loop] = {}
        for node in self.graph.nodes:
            for _, succ in node.successors():
                if self.dominates(succ, node):  # back edge node -> succ
                    loop = loops.get(succ)
                    if loop is None:
                        loop = loops[succ] = Loop(succ)
                    loop.latches.append(node)
                    work = [node]
                    while work:
                        n = work.pop()
                        if n in loop.nodes:
                            continue
                        loop.nodes.add(n)
                        work.extend(p for p, _ in n.preds)
        return loops

    def loop_of(self, header: InstructionNode) -> Optional[Loop]:
        return self.loops.get(header)

    def is_loop_header(self, node: InstructionNode) -> bool:
        return node in self.loops

    def forward_preds(self, node: InstructionNode) -> List[InstructionNode]:
        """Predecessors of ``node`` that are not sources of back edges into it."""
        return [p for p, _ in node.preds if not self.dominates(node, p)]
