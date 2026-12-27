class Array:
    def __init__(self, v=0):
        self.v = v
a, *mid, z = [Array(1), 2, 3, 4]
print(a.v, mid, z, type(a).__name__)
