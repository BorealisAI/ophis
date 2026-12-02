# Copyright (c) 2026-present, Royal Bank of Canada.
# All rights reserved.
#
# This source code is licensed under the license found in the
# COPYING.LESSER file in the root directory of this source tree.
#
# SPDX-License-Identifier: LGPL-3.0-only
"""Installed in place of the ophis.workbench package by a build made with
./configure --without-ophis-workbench
(Tools/ophis/build.sh --without-workbench)."""
raise ImportError("ophis.workbench is not part of this Python: it was built with "
                  "./configure --without-ophis-workbench")
