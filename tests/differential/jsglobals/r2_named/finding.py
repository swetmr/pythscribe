escape = True
class A:
    def escape(self):
        """A doc."""
        return 1
class B(A):
    def escape(self):
        """B doc."""
        return super().escape() + 1
print(A.escape.__doc__, B.escape.__doc__, B().escape())
