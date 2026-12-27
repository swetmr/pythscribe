def local():
    Object = 5
    class T:
        @property
        def x(self):
            """doc"""
            return Object
    return T().x, T.x.__doc__

def nested_def():
    def Object():
        return 1
    class T:
        @property
        def x(self):
            """doc"""
            return Object()
    return T().x, T.x.__doc__

def for_target(items):
    out = []
    for Object in items:
        class T:
            @property
            def x(self):
                """doc"""
                return 1
        out.append((T().x, T.x.__doc__))
    return out

def params(Reflect, Symbol, Array, Function, undefined):
    class T:
        @property
        def x(self):
            """doc"""
            return 2
        @x.setter
        def x(self, v):
            """setter doc"""
            pass
    return T().x, T.x.__doc__

class H:
    def m(self, Object, /, *, Reflect=None):
        class T:
            @property
            def x(self):
                """doc"""
                return 4
        return T().x, T.x.__doc__

print(local(), nested_def(), for_target([1, 2]), params(1, 2, 3, 4, 5), H().m(None))
