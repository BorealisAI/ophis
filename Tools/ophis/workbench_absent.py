"""Installed in place of the ophis.workbench package by a build made with
./configure --without-ophis-workbench
(Tools/ophis/build.sh --without-workbench)."""
raise ImportError("ophis.workbench is not part of this Python: it was built with "
                  "./configure --without-ophis-workbench")
