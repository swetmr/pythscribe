def f(Object):
    class T:
        @property
        def x(self):
            """doc"""
            return 0
    print(T().x)

f(None)
