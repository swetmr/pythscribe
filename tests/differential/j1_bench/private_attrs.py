# Class-private attribute access (`self.__v` means `self._Acc__v`): reads, writes and augmented
# assignment in a hot loop, beside the same loop over an ordinary attribute. Run by run_bench.py
# on two binaries; prints a checksum so both runs are checked for the same value.
class Acc:
    def __init__(self):
        self.__v = 0
        self.w = 0

    def private_step(self, i):
        self.__v += i
        if self.__v > 1000000:
            self.__v = self.__v - 1000000
        return self.__v

    def plain_step(self, i):
        self.w += i
        if self.w > 1000000:
            self.w = self.w - 1000000
        return self.w


def run(n):
    a = Acc()
    t = 0
    for i in range(n):
        t += a.private_step(i)
        t += a.plain_step(i)
    return t


print(run(2000000) % 1000003)
