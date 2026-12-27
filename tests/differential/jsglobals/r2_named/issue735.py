class T:
    def __init__(self):
        self._x = 4
    @property
    def x(self):
        """The x."""
        return self._x
t = T()
print(t.x, T.x.__doc__)
