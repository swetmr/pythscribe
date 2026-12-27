def escape(s):
    """F doc."""
    return '<' + s + '>'
class A:
    def escape(self, s):
        """M doc."""
        return escape(s)
print(A.escape.__doc__, escape.__doc__, A().escape('x'))
