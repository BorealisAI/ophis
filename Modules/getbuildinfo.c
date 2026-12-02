/*
 * Copyright (c) 2026-present, Royal Bank of Canada.
 * Copyright (c) 2001-present, Python Software Foundation.
 * All rights reserved.
 *
 * This source code is licensed under the licenses found in the
 * COPYING.LESSER and LICENSE-PYTHON files in the root directory of this
 * source tree.
 * ############################################################################
 * Code is based on CPython 3.14.7 (https://github.com/python/cpython) by the
 * Python Software Foundation, which is licensed under the Python Software
 * Foundation License Version 2.
 *
 * You may obtain a copy of the License at
 *
 *    https://docs.python.org/3.14/license.html
 *
 * ############################################################################
 */
#ifndef Py_BUILD_CORE_BUILTIN
#  define Py_BUILD_CORE_MODULE 1
#endif

#include "Python.h"
#include "pycore_pylifecycle.h"   // _Py_gitidentifier()
#include "ophis_version.h"

#ifndef DONT_HAVE_STDIO_H
#include <stdio.h>
#endif

#ifndef DATE
#ifdef __DATE__
#define DATE __DATE__
#else
#define DATE "Jan 01 1970"
#endif
#endif

#ifndef TIME
#ifdef __TIME__
#define TIME __TIME__
#else
#define TIME "00:00:00"
#endif
#endif

/* XXX Only unix build process has been tested */
#ifndef GITVERSION
#define GITVERSION ""
#endif
#ifndef GITTAG
#define GITTAG ""
#endif
#ifndef GITBRANCH
#define GITBRANCH ""
#endif

static int initialized = 0;
static char buildinfo[50 + sizeof(GITVERSION) + sizeof("ophis-" OPHIS_VERSION)];

const char *
Py_GetBuildInfo(void)
{
    if (initialized) {
        return buildinfo;
    }
    initialized = 1;
    const char *revision = _Py_gitversion();
    const char *sep = *revision ? ":" : "";
    /* The identifier before the colon names the Ophis release, not the git
       branch or tag; the revision after it is unchanged. */
    PyOS_snprintf(buildinfo, sizeof(buildinfo),
                  "ophis-" OPHIS_VERSION "%s%s, %.20s, %.9s", sep, revision,
                  DATE, TIME);
    return buildinfo;
}

const char *
_Py_gitversion(void)
{
    return GITVERSION;
}

const char *
_Py_gitidentifier(void)
{
    const char *gittag, *gitid;
    gittag = GITTAG;
    if ((*gittag) && strcmp(gittag, "undefined") != 0)
        gitid = gittag;
    else
        gitid = GITBRANCH;
    return gitid;
}
