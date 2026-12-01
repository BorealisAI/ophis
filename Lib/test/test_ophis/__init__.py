# SPDX-License-Identifier: LGPL-3.0-only
import os
from test.support import load_package_tests

def load_tests(*args):
    return load_package_tests(os.path.dirname(__file__), *args)
