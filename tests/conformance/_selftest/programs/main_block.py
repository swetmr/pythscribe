# the program is the started module, so its main block runs (#858: a runner that imports it skips the block)
print("module", __name__)
if __name__ == "__main__":
    print("main block")
