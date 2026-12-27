# (its own module: a function-local `def Object` called while a class `Object` exists elsewhere in the module is
# emitted as `new Object(...)`, a base behaviour)
def class_named():
    class Object:
        @property
        def x(self):
            """doc"""
            return 3
    return Object().x, Object.x.__doc__

print(class_named())
