def small2(n):
    n += 1
    if n == 2:
        raise ValueError
    return n


small2._always_inline_ = True


def fail(n):
    if n == 1:
        raise ValueError
    return n


fail._dont_inline_ = True


def small_call(n):
    result = fail(n)
    return result + 1


small_call._always_inline_ = True
