"""
Static analysis of an instruction list: the frame blocks and the stack
depth at each instruction.
"""
from rpython.flowspace.bytecode import BytecodeCorruption


def compute_block_stacks(instrs):
    """Compute the block stack and the stack depth at each instruction.

    Sets 'instr.frameblock' to the innermost FrameBlock (linked to the
    enclosing ones through their 'parent'), or None, and 'instr.stackdepth'
    to the number of values on the stack, or None if the instruction is
    unreachable.
    """
    BlockStackAnalysis(instrs).run()


class BlockStackAnalysis(object):
    """Abstract interpretation of a list of instructions, where the state at
    each position is the innermost FrameBlock and a tuple with the kinds of
    the values on the stack. A kind is a set of 'none' (the constant None),
    'signal' (a FlowSignal) and 'value' (anything else). Each instruction
    calls flow() for its successors in Instr.flow_static()."""

    NONE = frozenset(['none'])
    SIGNAL = frozenset(['signal'])
    VALUE = frozenset(['value'])

    def __init__(self, instrs):
        self.instrs = instrs
        self.states = [None] * len(instrs)
        self.frames = {}
        self.pending = []

    def run(self):
        self.flow(0, None, ())
        while self.pending:
            pos = self.pending.pop()
            frameblock, stack = self.states[pos]
            self.flow_to_handler(frameblock, stack)
            self.instrs[pos].flow_static(self, pos, frameblock, stack)
        for instr, state in zip(self.instrs, self.states):
            if state is None:
                instr.frameblock = None
                instr.stackdepth = None
            else:
                instr.frameblock, stack = state
                instr.stackdepth = len(stack)

    def frame(self, cls, target, depth, parent):
        """The FrameBlock for these arguments, created only once so that
        chains can be compared by identity."""
        key = (cls, target, depth, id(parent))
        try:
            return self.frames[key]
        except KeyError:
            result = self.frames[key] = cls(target, depth, parent)
            return result

    def flow(self, pos, frameblock, stack):
        if pos >= len(self.instrs):
            raise BytecodeCorruption("the bytecode falls off the end")
        old = self.states[pos]
        if old is None:
            self.states[pos] = (frameblock, stack)
            self.pending.append(pos)
            return
        oldblock, oldstack = old
        if oldblock is not frameblock or len(oldstack) != len(stack):
            raise BytecodeCorruption(
                "inconsistent block stack or stack depth at position %d"
                % (pos,))
        merged = tuple([a | b for a, b in zip(oldstack, stack)])
        if merged != oldstack:
            self.states[pos] = (frameblock, merged)
            self.pending.append(pos)

    def flow_to_handler(self, frameblock, stack):
        """Any instruction can raise: flow to the handler of the innermost
        frame block."""
        if frameblock is not None:
            frameblock.flow_static(self, stack)

    def pop_push(self, stack, npop, npush):
        if npop > len(stack):
            raise BytecodeCorruption("stack underflow")
        return stack[:len(stack) - npop] + (self.VALUE,) * npush

    def constant_kind(self, value):
        return self.NONE if value is None else self.VALUE

    def may_be_none(self, kind):
        return 'none' in kind
