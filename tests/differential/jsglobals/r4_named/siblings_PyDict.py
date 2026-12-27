from dataclasses import dataclass
from typing import Optional
class PyDict:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case PyDict(v=7):
            return 'seven'
        case PyDict(3):
            return 'three'
        case [PyDict(), *_] | PyDict():
            return 'other'
    return None
print(pick(PyDict(7)), pick(PyDict(3)), pick(PyDict(1)), pick([PyDict(2)]), pick(5))
match PyDict():
    case PyDict():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: PyDict
    maybe: Optional[PyDict] = None
    many: list[PyDict] | None = None
b = Box(PyDict(3), PyDict(4), [PyDict(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(PyDict(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(PyDict(), PyDict), issubclass(PyDict, (PyDict, int)), type(PyDict()) is PyDict, repr(PyDict).split('.')[-1])
class Sub(PyDict):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), PyDict))
def ann(x: PyDict, y: 'PyDict' = None) -> PyDict:
    return y or x
print(type(ann(PyDict(1))) is PyDict, ann(PyDict(1), PyDict(2)).v)
