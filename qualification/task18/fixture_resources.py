"""Use generator pytest fixtures with pytest's unconditional teardown semantics."""

from contextlib import contextmanager


@contextmanager
def fixture_resource(function, *args):
    generator = function.__wrapped__(*args)
    value = next(generator)
    try:
        yield value
    finally:
        try:
            next(generator)
        except StopIteration:
            pass
        else:
            generator.close()
            raise RuntimeError("Fixture yielded more than once")
