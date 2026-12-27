Object = 5
class T:
    Object = 3
    @property
    def x(self):
        """doc"""
        return Object
print(T().x, T.x.__doc__, T.Object)
