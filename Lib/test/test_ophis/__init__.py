import unittest


# The suite is still pytest, so `-m test` reports one skipped test with a
# pointer. The conversion to unittest replaces this class.
class PytestSuiteNotice(unittest.TestCase):
    @unittest.skip("test_ophis is a pytest suite for now: run ./python.exe -m pytest Lib/test/test_ophis")
    def test_pytest_suite(self):
        pass
