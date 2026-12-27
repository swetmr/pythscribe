Map = {'a': 1}
Set = 3
class C:
    def Map(self):
        """m doc."""
        return 'm'
    @staticmethod
    def Set():
        """s doc."""
        return 's'
    @classmethod
    def Number(cls):
        """c doc."""
        return 'c'
    @property
    def Error(self):
        """p doc."""
        return 'p'
Number = 5
print(C.Map.__doc__, C.Set.__doc__, C.Number.__doc__, C.Error.__doc__)
print(C().Map(), C.Set(), C.Number(), C().Error, Map, Set, Number)
