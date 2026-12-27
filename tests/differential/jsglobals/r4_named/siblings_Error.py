from dataclasses import dataclass
from typing import Optional
class Error:
    def __init__(self, v=0):
        self.v = v
    __match_args__ = ('v',)
def pick(s):
    match s:
        case Error(v=7):
            return 'seven'
        case Error(3):
            return 'three'
        case [Error(), *_] | Error():
            return 'other'
    return None
print(pick(Error(7)), pick(Error(3)), pick(Error(1)), pick([Error(2)]), pick(5))
match Error():
    case Error():
        print('class pattern', 1)
    case _:
        print('class pattern', 0)
@dataclass
class Box:
    item: Error
    maybe: Optional[Error] = None
    many: list[Error] | None = None
b = Box(Error(3), Error(4), [Error(5)])
print(type(b.item).__name__, b.maybe.v, b.many[0].v, Box(Error(1)).maybe)
@dataclass
class Self_:
    nxt: Optional['Self_'] = None
print(Self_(Self_()).nxt.nxt)
print(isinstance(Error(), Error), issubclass(Error, (Error, int)), type(Error()) is Error, repr(Error).split('.')[-1])
class Sub(Error):
    def __init__(self):
        super().__init__(9)
print(Sub().v, isinstance(Sub(), Error))
def ann(x: Error, y: 'Error' = None) -> Error:
    return y or x
print(type(ann(Error(1))) is Error, ann(Error(1), Error(2)).v)
