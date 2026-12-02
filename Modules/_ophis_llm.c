/*
 * Copyright (c) 2026-present, Royal Bank of Canada.
 * All rights reserved.
 *
 * This source code is licensed under the license found in the
 * COPYING.LESSER file in the root directory of this source tree.
 *
 * SPDX-License-Identifier: LGPL-3.0-only
 */
/* _ophis_llm: a thin, model-agnostic wrapper over the llama.cpp C API.

   It knows nothing about prompt formats.  It can load a GGUF file, tokenize
   text, generate a completion from a prompt string, look up a metadata
   string and list the compute devices.  The Python-facing interface does not
   assume any particular GPU backend.

   The module is built only when Tools/ophis/build.sh has built the engine
   and written the module's line into Modules/Setup.local.

   Threading: the GIL is released while the model loads and while the engine
   decodes and samples.  During generation it is taken again between tokens,
   so that Ctrl-C works and other Python threads make progress.  A Model runs
   one call at a time: a second call from another thread raises RuntimeError
   instead of waiting.

   Exit: every open model is closed from an atexit handler, before the C
   runtime tears down the Metal device (skipping this aborts the process).
*/

#define PY_SSIZE_T_CLEAN
#include "Python.h"

#include <stdint.h>
#include <string.h>
#include <sys/stat.h>
#include <errno.h>
#include <stdatomic.h>
#include <time.h>

#include "llama.h"
#include "ggml-backend.h"

#define OPHIS_MAX_CTX (1 << 22)

typedef struct ModelObject {
    PyObject_HEAD
    struct llama_model *model;
    struct llama_context *ctx;
    const struct llama_vocab *vocab;
    PyObject *path;           /* str */
    int32_t n_ctx;            /* the context's actual size */
    int32_t n_ctx_train;
    int32_t n_vocab;
    int busy;                 /* guarded by the GIL: a call is running */
    _Atomic int cancel;       /* set at interpreter exit: stop the running call */
    /* The tokens currently in the KV cache (sequence 0), so the next call can
       reuse a shared prefix instead of decoding it again. */
    llama_token *cache;
    Py_ssize_t cache_len;
    Py_ssize_t cache_cap;
    struct ModelObject *prev, *next;   /* the registry of open models */
} ModelObject;

static PyTypeObject *Model_Type = NULL;
static PyTypeObject *Result_Type = NULL;
static ModelObject *open_models = NULL;
static int backend_ready = 0;
static int atexit_registered = 0;

/* ---- logging --------------------------------------------------------- */

static _Thread_local char last_error[300];

static void
quiet_log(enum ggml_log_level level, const char *text, void *user_data)
{
    (void)user_data;
    if (level == GGML_LOG_LEVEL_ERROR && text != NULL) {
        size_t n = strlen(text);
        while (n > 0 && (text[n - 1] == '\n' || text[n - 1] == '\r')) {
            n--;
        }
        if (n >= sizeof(last_error)) {
            n = sizeof(last_error) - 1;
        }
        memcpy(last_error, text, n);
        last_error[n] = '\0';
    }
}

static void
ensure_backend(void)
{
    if (!backend_ready) {
        llama_log_set(quiet_log, NULL);
        llama_backend_init();
        llama_log_set(quiet_log, NULL);
        backend_ready = 1;
    }
}

/* ---- registry of open models ----------------------------------------- */

static void
registry_add(ModelObject *m)
{
    m->prev = NULL;
    m->next = open_models;
    if (open_models != NULL) {
        open_models->prev = m;
    }
    open_models = m;
}

static void
registry_remove(ModelObject *m)
{
    if (m->prev != NULL) {
        m->prev->next = m->next;
    }
    else if (open_models == m) {
        open_models = m->next;
    }
    if (m->next != NULL) {
        m->next->prev = m->prev;
    }
    m->prev = m->next = NULL;
}

static void
model_release(ModelObject *m)
{
    if (m->ctx != NULL) {
        llama_free(m->ctx);
        m->ctx = NULL;
    }
    if (m->model != NULL) {
        llama_model_free(m->model);
        m->model = NULL;
    }
    m->vocab = NULL;
    if (m->cache != NULL) {
        PyMem_Free(m->cache);
        m->cache = NULL;
    }
    m->cache_len = m->cache_cap = 0;
    registry_remove(m);
}

/* ---- Model ------------------------------------------------------------ */

/* Called by the engine from the decoding thread (no GIL): true asks it to
   stop.  Honoured by the CPU backend; between tokens the generation loop
   checks the same flag, which is what stops a GPU run. */
static bool
abort_cb(void *data)
{
    return atomic_load((_Atomic int *)data) != 0;
}

static int
check_open(ModelObject *self)
{
    if (self->model == NULL) {
        PyErr_SetString(PyExc_ValueError, "the model is closed");
        return -1;
    }
    if (self->busy) {
        PyErr_SetString(PyExc_RuntimeError,
                        "the model is in use by another thread");
        return -1;
    }
    return 0;
}

static PyObject *
Model_new(PyTypeObject *type, PyObject *args, PyObject *kwds)
{
    static char *kwlist[] = {"path", "n_ctx", "n_gpu_layers", NULL};
    PyObject *path_arg;
    int n_ctx = 8192;
    int n_gpu_layers = -1;
    if (!PyArg_ParseTupleAndKeywords(args, kwds, "O|$ii:Model", kwlist,
                                     &path_arg, &n_ctx, &n_gpu_layers)) {
        return NULL;
    }
    if (n_ctx <= 0 || n_ctx > OPHIS_MAX_CTX) {
        PyErr_Format(PyExc_ValueError,
                     "n_ctx must be between 1 and %d, not %d",
                     OPHIS_MAX_CTX, n_ctx);
        return NULL;
    }

    PyObject *fs = NULL;
    if (!PyUnicode_FSConverter(path_arg, &fs)) {
        return NULL;
    }
    const char *cpath = PyBytes_AS_STRING(fs);
    if (strlen(cpath) != (size_t)PyBytes_GET_SIZE(fs)) {
        Py_DECREF(fs);
        PyErr_SetString(PyExc_ValueError, "embedded null byte in path");
        return NULL;
    }

    struct stat st;
    if (stat(cpath, &st) != 0) {
        PyErr_SetFromErrnoWithFilenameObject(PyExc_OSError, path_arg);
        Py_DECREF(fs);
        return NULL;
    }
    if (S_ISDIR(st.st_mode)) {
        errno = EISDIR;
        PyErr_SetFromErrnoWithFilenameObject(PyExc_OSError, path_arg);
        Py_DECREF(fs);
        return NULL;
    }
    /* A cheap check that gives a clear message for the common mistake. */
    FILE *f = fopen(cpath, "rb");
    if (f == NULL) {
        PyErr_SetFromErrnoWithFilenameObject(PyExc_OSError, path_arg);
        Py_DECREF(fs);
        return NULL;
    }
    char magic[4] = {0};
    size_t got = fread(magic, 1, 4, f);
    fclose(f);
    if (got != 4 || memcmp(magic, "GGUF", 4) != 0) {
        PyErr_Format(PyExc_ValueError, "not a GGUF model file: %s", cpath);
        Py_DECREF(fs);
        return NULL;
    }

    ensure_backend();

    struct llama_model_params mp = llama_model_default_params();
    mp.n_gpu_layers = n_gpu_layers;
    mp.progress_callback = NULL;
    mp.progress_callback_user_data = NULL;

    struct llama_context_params cp = llama_context_default_params();
    cp.n_ctx = (uint32_t)n_ctx;
    /* Keep the full sliding-window cache so that dropping the tail of the
       sequence (prefix reuse) is always valid. */
    cp.swa_full = true;

    struct llama_model *model = NULL;
    struct llama_context *ctx = NULL;
    char err_model[sizeof(last_error)] = "";
    char err_ctx[sizeof(last_error)] = "";

    Py_BEGIN_ALLOW_THREADS
    last_error[0] = '\0';
    model = llama_model_load_from_file(cpath, mp);
    if (model == NULL) {
        memcpy(err_model, last_error, sizeof(last_error));
    }
    else {
        last_error[0] = '\0';
        ctx = llama_init_from_model(model, cp);
        if (ctx == NULL) {
            memcpy(err_ctx, last_error, sizeof(last_error));
        }
    }
    Py_END_ALLOW_THREADS

    if (model == NULL) {
        PyErr_Format(PyExc_ValueError, "could not load the model %s%s%s",
                     cpath, err_model[0] ? ": " : "", err_model);
        Py_DECREF(fs);
        return NULL;
    }
    if (ctx == NULL) {
        llama_model_free(model);
        PyErr_Format(PyExc_RuntimeError,
                     "could not create a context of %d tokens for %s "
                     "(out of memory?)%s%s",
                     n_ctx, cpath, err_ctx[0] ? ": " : "", err_ctx);
        Py_DECREF(fs);
        return NULL;
    }

    ModelObject *self = (ModelObject *)type->tp_alloc(type, 0);
    if (self == NULL) {
        llama_free(ctx);
        llama_model_free(model);
        Py_DECREF(fs);
        return NULL;
    }
    self->model = model;
    self->ctx = ctx;
    atomic_init(&self->cancel, 0);
    llama_set_abort_callback(ctx, abort_cb, &self->cancel);
    self->vocab = llama_model_get_vocab(model);
    self->path = PyUnicode_DecodeFSDefault(cpath);
    self->n_ctx = (int32_t)llama_n_ctx(ctx);
    self->n_ctx_train = llama_model_n_ctx_train(model);
    self->n_vocab = llama_vocab_n_tokens(self->vocab);
    Py_DECREF(fs);
    if (self->path == NULL) {
        model_release(self);
        Py_DECREF(self);
        return NULL;
    }
    registry_add(self);
    return (PyObject *)self;
}

static int
Model_traverse(PyObject *op, visitproc visit, void *arg)
{
    Py_VISIT(Py_TYPE(op));
    return 0;
}

static void
Model_dealloc(PyObject *op)
{
    ModelObject *self = (ModelObject *)op;
    PyTypeObject *tp = Py_TYPE(op);
    PyObject_GC_UnTrack(op);
    model_release(self);
    Py_XDECREF(self->path);
    tp->tp_free(op);
    Py_DECREF(tp);
}

static PyObject *
Model_close(PyObject *op, PyObject *Py_UNUSED(ignored))
{
    ModelObject *self = (ModelObject *)op;
    if (self->busy) {
        PyErr_SetString(PyExc_RuntimeError,
                        "the model is in use by another thread");
        return NULL;
    }
    model_release(self);
    Py_RETURN_NONE;
}

static PyObject *
Model_enter(PyObject *op, PyObject *Py_UNUSED(ignored))
{
    if (((ModelObject *)op)->model == NULL) {
        PyErr_SetString(PyExc_ValueError, "the model is closed");
        return NULL;
    }
    return Py_NewRef(op);
}

static PyObject *
Model_exit(PyObject *op, PyObject *Py_UNUSED(args))
{
    return Model_close(op, NULL);
}

static PyObject *
Model_repr(PyObject *op)
{
    ModelObject *self = (ModelObject *)op;
    return PyUnicode_FromFormat("<_ophis_llm.Model %R n_ctx=%d%s>",
                                self->path, self->n_ctx,
                                self->model == NULL ? " closed" : "");
}

/* Tokenize into a malloc'd array.  Returns the count, or -1 with an
   exception set.  The caller frees *out with PyMem_Free. */
static Py_ssize_t
tokenize_text(ModelObject *self, const char *text, Py_ssize_t len,
              int add_bos, int special, llama_token **out)
{
    if (len > INT32_MAX / 2) {
        PyErr_SetString(PyExc_OverflowError, "text is too long");
        return -1;
    }
    int32_t cap = (int32_t)len + 16;
    llama_token *toks = PyMem_Malloc(sizeof(llama_token) * (size_t)cap);
    if (toks == NULL) {
        PyErr_NoMemory();
        return -1;
    }
    int32_t n = llama_tokenize(self->vocab, text, (int32_t)len, toks, cap,
                               add_bos, special);
    if (n < 0) {
        if (n == INT32_MIN) {
            PyMem_Free(toks);
            PyErr_SetString(PyExc_OverflowError, "text is too long");
            return -1;
        }
        cap = -n;
        llama_token *bigger = PyMem_Realloc(toks, sizeof(llama_token) * (size_t)cap);
        if (bigger == NULL) {
            PyMem_Free(toks);
            PyErr_NoMemory();
            return -1;
        }
        toks = bigger;
        n = llama_tokenize(self->vocab, text, (int32_t)len, toks, cap,
                           add_bos, special);
        if (n < 0) {
            PyMem_Free(toks);
            PyErr_SetString(PyExc_RuntimeError, "tokenization failed");
            return -1;
        }
    }
    *out = toks;
    return n;
}

/* Turn a prompt into tokens.  A str is tokenized as a whole with special
   tokens parsed (and no beginning-of-sequence token added).  Otherwise the
   prompt is a sequence whose items are token ids (int) or (text, special)
   pairs: text is tokenized on its own, with special-token text parsed only
   when `special` is true.  A renderer uses that to mark message content as
   plain text, so content that spells a control token stays text.  Returns the
   count, or -1 with an exception set; the caller frees *out. */
static Py_ssize_t
prompt_to_tokens(ModelObject *self, PyObject *prompt, llama_token **out)
{
    *out = NULL;
    if (PyUnicode_Check(prompt)) {
        Py_ssize_t len;
        const char *text = PyUnicode_AsUTF8AndSize(prompt, &len);
        if (text == NULL) {
            return -1;
        }
        return tokenize_text(self, text, len, 0, 1, out);
    }
    PyObject *seq = PySequence_Fast(prompt,
        "prompt must be a str or a sequence of token ids and (text, special) pairs");
    if (seq == NULL) {
        return -1;
    }
    Py_ssize_t items = PySequence_Fast_GET_SIZE(seq);
    llama_token *all = NULL;
    Py_ssize_t n = 0, cap = 0;
    for (Py_ssize_t i = 0; i < items; i++) {
        PyObject *item = PySequence_Fast_GET_ITEM(seq, i);
        llama_token *part = NULL;
        Py_ssize_t np;
        llama_token single;
        if (PyLong_Check(item)) {
            long v = PyLong_AsLong(item);
            if (v == -1 && PyErr_Occurred()) {
                goto fail;
            }
            if (v < 0 || v >= self->n_vocab) {
                PyErr_Format(PyExc_ValueError, "token id %ld is outside the vocabulary", v);
                goto fail;
            }
            single = (llama_token)v;
            part = &single;
            np = 1;
        }
        else {
            PyObject *text_obj, *flag_obj;
            if (!PyTuple_Check(item) || PyTuple_GET_SIZE(item) != 2) {
                PyErr_SetString(PyExc_TypeError,
                    "prompt items must be token ids or (text, special) pairs");
                goto fail;
            }
            text_obj = PyTuple_GET_ITEM(item, 0);
            flag_obj = PyTuple_GET_ITEM(item, 1);
            if (!PyUnicode_Check(text_obj)) {
                PyErr_SetString(PyExc_TypeError, "the text of a (text, special) pair must be str");
                goto fail;
            }
            int special = PyObject_IsTrue(flag_obj);
            if (special < 0) {
                goto fail;
            }
            Py_ssize_t len;
            const char *text = PyUnicode_AsUTF8AndSize(text_obj, &len);
            if (text == NULL) {
                goto fail;
            }
            if (len == 0) {
                continue;
            }
            llama_token *seg = NULL;
            np = tokenize_text(self, text, len, 0, special, &seg);
            if (np < 0) {
                goto fail;
            }
            part = seg;
            if (cap < n + np) {
                Py_ssize_t newcap = cap ? cap : 256;
                while (newcap < n + np) {
                    newcap *= 2;
                }
                llama_token *bigger = PyMem_Realloc(all, sizeof(llama_token) * (size_t)newcap);
                if (bigger == NULL) {
                    PyMem_Free(seg);
                    PyErr_NoMemory();
                    goto fail;
                }
                all = bigger;
                cap = newcap;
            }
            memcpy(all + n, part, sizeof(llama_token) * (size_t)np);
            n += np;
            PyMem_Free(seg);
            continue;
        }
        /* a single token id */
        if (cap < n + 1) {
            Py_ssize_t newcap = cap ? cap * 2 : 256;
            llama_token *bigger = PyMem_Realloc(all, sizeof(llama_token) * (size_t)newcap);
            if (bigger == NULL) {
                PyErr_NoMemory();
                goto fail;
            }
            all = bigger;
            cap = newcap;
        }
        all[n++] = *part;
    }
    Py_DECREF(seq);
    *out = all;
    return n;
fail:
    PyMem_Free(all);
    Py_DECREF(seq);
    return -1;
}

static PyObject *
Model_tokenize_prompt(PyObject *op, PyObject *prompt)
{
    ModelObject *self = (ModelObject *)op;
    if (check_open(self) < 0) {
        return NULL;
    }
    self->busy = 1;   /* the pair parsing can run Python code */
    llama_token *toks = NULL;
    Py_ssize_t n = prompt_to_tokens(self, prompt, &toks);
    self->busy = 0;
    if (n < 0) {
        return NULL;
    }
    PyObject *list = PyList_New(n);
    for (Py_ssize_t i = 0; list != NULL && i < n; i++) {
        PyObject *v = PyLong_FromLong(toks[i]);
        if (v == NULL) {
            Py_CLEAR(list);
            break;
        }
        PyList_SET_ITEM(list, i, v);
    }
    PyMem_Free(toks);
    return list;
}

static PyObject *
Model_tokenize(PyObject *op, PyObject *args, PyObject *kwds)
{
    ModelObject *self = (ModelObject *)op;
    static char *kwlist[] = {"text", "add_bos", "special", NULL};
    PyObject *text_arg;
    int add_bos = 1, special = 0;
    if (!PyArg_ParseTupleAndKeywords(args, kwds, "O|pp:tokenize", kwlist,
                                     &text_arg, &add_bos, &special)) {
        return NULL;
    }
    if (check_open(self) < 0) {
        return NULL;
    }
    const char *text;
    Py_ssize_t len;
    if (PyUnicode_Check(text_arg)) {
        text = PyUnicode_AsUTF8AndSize(text_arg, &len);
        if (text == NULL) {
            return NULL;
        }
    }
    else if (PyBytes_Check(text_arg)) {
        text = PyBytes_AS_STRING(text_arg);
        len = PyBytes_GET_SIZE(text_arg);
    }
    else {
        PyErr_Format(PyExc_TypeError, "text must be str or bytes, not %s",
                     Py_TYPE(text_arg)->tp_name);
        return NULL;
    }
    llama_token *toks = NULL;
    Py_ssize_t n = tokenize_text(self, text, len, add_bos, special, &toks);
    if (n < 0) {
        return NULL;
    }
    PyObject *list = PyList_New(n);
    if (list != NULL) {
        for (Py_ssize_t i = 0; i < n; i++) {
            PyObject *v = PyLong_FromLong(toks[i]);
            if (v == NULL) {
                Py_CLEAR(list);
                break;
            }
            PyList_SET_ITEM(list, i, v);
        }
    }
    PyMem_Free(toks);
    return list;
}

/* The vocabulary entries with the CONTROL attribute, as (id, text) pairs. */
static PyObject *
Model_control_tokens(PyObject *op, PyObject *Py_UNUSED(args))
{
    ModelObject *self = (ModelObject *)op;
    if (check_open(self) < 0) {
        return NULL;
    }
    PyObject *list = PyList_New(0);
    if (list == NULL) {
        return NULL;
    }
    for (int32_t id = 0; id < self->n_vocab; id++) {
        if (!(llama_vocab_get_attr(self->vocab, id) & LLAMA_TOKEN_ATTR_CONTROL)) {
            continue;
        }
        const char *text = llama_vocab_get_text(self->vocab, id);
        if (text == NULL || text[0] == '\0') {
            continue;
        }
        PyObject *pair = Py_BuildValue("(is)", (int)id, text);
        if (pair == NULL || PyList_Append(list, pair) < 0) {
            Py_XDECREF(pair);
            Py_DECREF(list);
            return NULL;
        }
        Py_DECREF(pair);
    }
    return list;
}

/* The text of a sequence of token ids, control tokens included. */
static PyObject *
Model_detokenize(PyObject *op, PyObject *arg)
{
    ModelObject *self = (ModelObject *)op;
    if (check_open(self) < 0) {
        return NULL;
    }
    PyObject *seq = PySequence_Fast(arg, "detokenize() needs a sequence of token ids");
    if (seq == NULL) {
        return NULL;
    }
    PyObject *bytes = PyBytes_FromStringAndSize(NULL, 0);
    Py_ssize_t items = PySequence_Fast_GET_SIZE(seq);
    for (Py_ssize_t i = 0; bytes != NULL && i < items; i++) {
        long v = PyLong_AsLong(PySequence_Fast_GET_ITEM(seq, i));
        if (v == -1 && PyErr_Occurred()) {
            Py_CLEAR(bytes);
            break;
        }
        if (v < 0 || v >= self->n_vocab) {
            PyErr_Format(PyExc_ValueError, "token id %ld is outside the vocabulary", v);
            Py_CLEAR(bytes);
            break;
        }
        char piece[128];
        int32_t n = llama_token_to_piece(self->vocab, (llama_token)v, piece,
                                         sizeof(piece), 0, true);
        if (n < 0) {
            PyErr_Format(PyExc_RuntimeError,
                         "the engine could not render token %ld as text", v);
            Py_CLEAR(bytes);
            break;
        }
        PyObject *chunk = PyBytes_FromStringAndSize(piece, n);
        if (chunk == NULL) {
            Py_CLEAR(bytes);
            break;
        }
        PyBytes_ConcatAndDel(&bytes, chunk);
    }
    Py_DECREF(seq);
    if (bytes == NULL) {
        return NULL;
    }
    PyObject *text = PyUnicode_DecodeUTF8(PyBytes_AS_STRING(bytes),
                                          PyBytes_GET_SIZE(bytes), "replace");
    Py_DECREF(bytes);
    return text;
}

static PyObject *
Model_metadata(PyObject *op, PyObject *arg)
{
    ModelObject *self = (ModelObject *)op;
    if (!PyUnicode_Check(arg)) {
        PyErr_Format(PyExc_TypeError, "key must be str, not %s",
                     Py_TYPE(arg)->tp_name);
        return NULL;
    }
    if (check_open(self) < 0) {
        return NULL;
    }
    const char *key = PyUnicode_AsUTF8(arg);
    if (key == NULL) {
        return NULL;
    }
    char probe[1];
    int32_t need = llama_model_meta_val_str(self->model, key, probe, sizeof(probe));
    if (need < 0) {
        Py_RETURN_NONE;
    }
    char *buf = PyMem_Malloc((size_t)need + 1);
    if (buf == NULL) {
        return PyErr_NoMemory();
    }
    int32_t got = llama_model_meta_val_str(self->model, key, buf, (size_t)need + 1);
    PyObject *res = NULL;
    if (got < 0) {
        res = Py_NewRef(Py_None);
    }
    else {
        res = PyUnicode_DecodeUTF8(buf, got, "replace");
    }
    PyMem_Free(buf);
    return res;
}

/* ---- generation ------------------------------------------------------- */

typedef struct {
    const char *s;
    Py_ssize_t len;
} StopString;

/* Collect the stop strings.  *keep holds the sequence so the UTF-8 buffers
   stay valid. */
static int
parse_stop(PyObject *stop, StopString **out, Py_ssize_t *n_out, PyObject **keep)
{
    *out = NULL;
    *n_out = 0;
    *keep = NULL;
    if (stop == NULL || stop == Py_None) {
        return 0;
    }
    PyObject *seq;
    if (PyUnicode_Check(stop)) {
        seq = PyTuple_Pack(1, stop);
    }
    else {
        seq = PySequence_Fast(stop, "stop must be a string or a sequence of strings");
    }
    if (seq == NULL) {
        return -1;
    }
    Py_ssize_t n = PySequence_Fast_GET_SIZE(seq);
    StopString *arr = PyMem_Calloc((size_t)(n ? n : 1), sizeof(StopString));
    if (arr == NULL) {
        Py_DECREF(seq);
        PyErr_NoMemory();
        return -1;
    }
    for (Py_ssize_t i = 0; i < n; i++) {
        PyObject *item = PySequence_Fast_GET_ITEM(seq, i);
        if (!PyUnicode_Check(item)) {
            PyErr_Format(PyExc_TypeError,
                         "stop strings must be str, not %s",
                         Py_TYPE(item)->tp_name);
            goto error;
        }
        arr[i].s = PyUnicode_AsUTF8AndSize(item, &arr[i].len);
        if (arr[i].s == NULL) {
            goto error;
        }
        if (arr[i].len == 0) {
            PyErr_SetString(PyExc_ValueError, "stop strings must not be empty");
            goto error;
        }
    }
    *out = arr;
    *n_out = n;
    *keep = seq;
    return 0;
error:
    PyMem_Free(arr);
    Py_DECREF(seq);
    return -1;
}

typedef struct {
    char *data;
    Py_ssize_t len, cap;
} Buf;

static int
buf_append(Buf *b, const char *s, Py_ssize_t n)
{
    if (b->len + n + 1 > b->cap) {
        Py_ssize_t cap = b->cap ? b->cap : 256;
        while (cap < b->len + n + 1) {
            cap *= 2;
        }
        char *d = PyMem_Realloc(b->data, (size_t)cap);
        if (d == NULL) {
            return -1;
        }
        b->data = d;
        b->cap = cap;
    }
    memcpy(b->data + b->len, s, (size_t)n);
    b->len += n;
    b->data[b->len] = '\0';
    return 0;
}

/* Find the earliest stop string that ends inside the new tail.  `from` is
   where the previously-checked text ended. */
static Py_ssize_t
find_stop(const Buf *b, Py_ssize_t from, const StopString *stops, Py_ssize_t n)
{
    Py_ssize_t best = -1;
    for (Py_ssize_t i = 0; i < n; i++) {
        Py_ssize_t start = from - (stops[i].len - 1);
        if (start < 0) {
            start = 0;
        }
        if (b->len - start < stops[i].len) {
            continue;
        }
        const char *hit = NULL;
        const char *hay = b->data + start;
        Py_ssize_t hay_len = b->len - start;
        for (Py_ssize_t k = 0; k + stops[i].len <= hay_len; k++) {
            if (memcmp(hay + k, stops[i].s, (size_t)stops[i].len) == 0) {
                hit = hay + k;
                break;
            }
        }
        if (hit != NULL) {
            Py_ssize_t at = hit - b->data;
            if (best < 0 || at < best) {
                best = at;
            }
        }
    }
    return best;
}

static int
cache_reserve(ModelObject *m, Py_ssize_t need)
{
    if (need <= m->cache_cap) {
        return 0;
    }
    Py_ssize_t cap = m->cache_cap ? m->cache_cap : 1024;
    while (cap < need) {
        cap *= 2;
    }
    llama_token *c = PyMem_Realloc(m->cache, sizeof(llama_token) * (size_t)cap);
    if (c == NULL) {
        PyErr_NoMemory();
        return -1;
    }
    m->cache = c;
    m->cache_cap = cap;
    return 0;
}

static void
cache_reset(ModelObject *m)
{
    if (m->ctx != NULL) {
        llama_memory_clear(llama_get_memory(m->ctx), true);
    }
    m->cache_len = 0;
}

static PyObject *
make_result(PyObject *text, const char *reason, Py_ssize_t n_prompt, Py_ssize_t n_gen)
{
    PyObject *r = PyStructSequence_New(Result_Type);
    if (r == NULL) {
        Py_DECREF(text);
        return NULL;
    }
    PyStructSequence_SET_ITEM(r, 0, text);
    PyStructSequence_SET_ITEM(r, 1, PyUnicode_FromString(reason));
    PyStructSequence_SET_ITEM(r, 2, PyLong_FromSsize_t(n_prompt));
    PyStructSequence_SET_ITEM(r, 3, PyLong_FromSsize_t(n_gen));
    if (PyErr_Occurred()) {
        Py_DECREF(r);
        return NULL;
    }
    return r;
}

static PyObject *
generate_impl(ModelObject *self, PyObject *args, PyObject *kwds)
{
    static char *kwlist[] = {"prompt", "max_tokens", "temperature", "top_p",
                             "top_k", "min_p", "stop", "seed", NULL};
    PyObject *prompt_arg;
    PyObject *max_tokens_obj = NULL, *stop_obj = NULL, *seed_obj = NULL;
    double temperature = 0.8, top_p = 0.95, min_p = 0.05;
    int top_k = 40;
    if (!PyArg_ParseTupleAndKeywords(args, kwds, "O|$OddidOO:generate", kwlist,
                                     &prompt_arg,
                                     &max_tokens_obj, &temperature, &top_p,
                                     &top_k, &min_p, &stop_obj, &seed_obj)) {
        return NULL;
    }

    Py_ssize_t max_tokens = -1;   /* unlimited: bounded by the context */
    if (max_tokens_obj != NULL && max_tokens_obj != Py_None) {
        max_tokens = PyLong_AsSsize_t(max_tokens_obj);
        if (max_tokens == -1 && PyErr_Occurred()) {
            return NULL;
        }
        if (max_tokens < 0) {
            PyErr_SetString(PyExc_ValueError,
                            "max_tokens must be None or >= 0");
            return NULL;
        }
    }
    if (!(temperature >= 0.0)) {
        PyErr_SetString(PyExc_ValueError, "temperature must be >= 0");
        return NULL;
    }
    if (!(top_p > 0.0 && top_p <= 1.0)) {
        PyErr_SetString(PyExc_ValueError, "top_p must be in (0, 1]");
        return NULL;
    }
    if (!(min_p >= 0.0 && min_p <= 1.0)) {
        PyErr_SetString(PyExc_ValueError, "min_p must be in [0, 1]");
        return NULL;
    }
    if (top_k < 0) {
        PyErr_SetString(PyExc_ValueError, "top_k must be >= 0");
        return NULL;
    }
    uint32_t seed = LLAMA_DEFAULT_SEED;
    if (seed_obj != NULL && seed_obj != Py_None) {
        unsigned long long s = PyLong_AsUnsignedLongLong(seed_obj);
        if (s == (unsigned long long)-1 && PyErr_Occurred()) {
            if (PyErr_ExceptionMatches(PyExc_OverflowError)) {
                PyErr_Clear();
                PyErr_SetString(PyExc_ValueError,
                                "seed must be None or an integer in [0, 2**32)");
            }
            return NULL;   /* anything else (a float, say) stays a TypeError */
        }
        if (s > UINT32_MAX) {
            PyErr_SetString(PyExc_ValueError,
                            "seed must be None or an integer in [0, 2**32)");
            return NULL;
        }
        seed = (uint32_t)s;
    }
    StopString *stops = NULL;
    Py_ssize_t n_stops = 0;
    PyObject *stop_keep = NULL;
    if (parse_stop(stop_obj, &stops, &n_stops, &stop_keep) < 0) {
        return NULL;
    }

    /* The beginning-of-sequence token is part of the prompt (the renderer
       writes it), so none is added here. */
    llama_token *prompt = NULL;
    Py_ssize_t n_prompt = prompt_to_tokens(self, prompt_arg, &prompt);
    if (n_prompt < 0) {
        goto fail_stops;
    }
    if (n_prompt == 0) {
        PyMem_Free(prompt);
        PyErr_SetString(PyExc_ValueError, "the prompt is empty");
        goto fail_stops;
    }
    if (n_prompt >= self->n_ctx) {
        PyMem_Free(prompt);
        PyErr_Format(PyExc_ValueError,
                     "the prompt is %zd tokens; the context holds %d",
                     n_prompt, self->n_ctx);
        goto fail_stops;
    }

    PyObject *result = NULL;
    Buf out = {NULL, 0, 0};
    struct llama_sampler *smpl = NULL;
    const char *reason = "length";
    Py_ssize_t n_gen = 0;
    int ok = 0;

    if (max_tokens == 0) {
        result = make_result(PyUnicode_FromString(""), "length", n_prompt, 0);
        PyMem_Free(prompt);
        PyMem_Free(stops);
        Py_XDECREF(stop_keep);
        return result;
    }

    /* Reuse the KV cache for the shared prefix.  At least the last prompt
       token is decoded again so the engine has logits for it. */
    Py_ssize_t keep = 0;
    while (keep < self->cache_len && keep < n_prompt - 1
           && self->cache[keep] == prompt[keep]) {
        keep++;
    }
    if (keep < self->cache_len) {
        if (keep == 0
            || !llama_memory_seq_rm(llama_get_memory(self->ctx), 0, (llama_pos)keep, -1)) {
            cache_reset(self);
            keep = 0;
        }
        else {
            self->cache_len = keep;
        }
    }

    {
        struct llama_sampler_chain_params sp = llama_sampler_chain_default_params();
        smpl = llama_sampler_chain_init(sp);
        if (temperature == 0.0) {
            llama_sampler_chain_add(smpl, llama_sampler_init_greedy());
        }
        else {
            llama_sampler_chain_add(smpl, llama_sampler_init_top_k(top_k));
            llama_sampler_chain_add(smpl, llama_sampler_init_top_p((float)top_p, 1));
            llama_sampler_chain_add(smpl, llama_sampler_init_min_p((float)min_p, 1));
            llama_sampler_chain_add(smpl, llama_sampler_init_temp((float)temperature));
            llama_sampler_chain_add(smpl, llama_sampler_init_dist(seed));
        }
    }

    if (cache_reserve(self, self->n_ctx + 1) < 0) {
        goto done;
    }

    /* Decode the part of the prompt not already in the cache. */
    uint32_t n_batch = llama_n_batch(self->ctx);
    if (n_batch == 0) {
        n_batch = 512;
    }
    Py_ssize_t pos = keep;
    while (pos < n_prompt) {
        int32_t chunk = (int32_t)((n_prompt - pos) < (Py_ssize_t)n_batch
                                  ? (n_prompt - pos) : (Py_ssize_t)n_batch);
        int32_t rc;
        if (atomic_load(&self->cancel)) {
            goto cancelled;
        }
        Py_BEGIN_ALLOW_THREADS
        rc = llama_decode(self->ctx, llama_batch_get_one(prompt + pos, chunk));
        Py_END_ALLOW_THREADS
        if (rc != 0) {
            if (atomic_load(&self->cancel)) {
                goto cancelled;
            }
            cache_reset(self);
            PyErr_Format(PyExc_RuntimeError,
                         "the engine failed to process the prompt (code %d)", rc);
            goto done;
        }
        memcpy(self->cache + pos, prompt + pos, sizeof(llama_token) * (size_t)chunk);
        pos += chunk;
        self->cache_len = pos;
        if (PyErr_CheckSignals() < 0) {
            cache_reset(self);
            goto done;
        }
    }

    Py_ssize_t checked = 0;
    for (;;) {
        llama_token tok;
        int eog;
        char piece[128];
        int32_t plen_piece;
        if (atomic_load(&self->cancel)) {
            goto cancelled;
        }
        Py_BEGIN_ALLOW_THREADS
        tok = llama_sampler_sample(smpl, self->ctx, -1);
        eog = llama_vocab_is_eog(self->vocab, tok);
        plen_piece = eog ? 0 : llama_token_to_piece(self->vocab, tok, piece,
                                                    sizeof(piece), 0, true);
        Py_END_ALLOW_THREADS
        if (eog) {
            reason = "eos";
            break;
        }
        if (plen_piece < 0) {
            /* a long piece: ask again with a buffer of the right size */
            int32_t need = -plen_piece;
            char *big = PyMem_Malloc((size_t)need);
            if (big == NULL) {
                PyErr_NoMemory();
                goto done;
            }
            int32_t n2 = llama_token_to_piece(self->vocab, tok, big, need, 0, true);
            if (n2 < 0) {
                PyMem_Free(big);
                cache_reset(self);
                PyErr_Format(PyExc_RuntimeError,
                             "the engine could not render token %d as text", (int)tok);
                goto done;
            }
            if (n2 > 0 && buf_append(&out, big, n2) < 0) {
                PyMem_Free(big);
                PyErr_NoMemory();
                goto done;
            }
            PyMem_Free(big);
        }
        else if (plen_piece > 0 && buf_append(&out, piece, plen_piece) < 0) {
            PyErr_NoMemory();
            goto done;
        }
        n_gen++;

        if (n_stops > 0) {
            Py_ssize_t at = find_stop(&out, checked, stops, n_stops);
            if (at >= 0) {
                out.len = at;
                if (out.data != NULL) {
                    out.data[at] = '\0';
                }
                reason = "stop";
                /* the stop token was sampled but not decoded: not cached */
                break;
            }
            checked = out.len;
        }
        if (max_tokens >= 0 && n_gen >= max_tokens) {
            reason = "length";
            break;
        }
        if (self->cache_len + 1 > self->n_ctx) {
            reason = "context";
            break;
        }
        int32_t rc;
        Py_BEGIN_ALLOW_THREADS
        rc = llama_decode(self->ctx, llama_batch_get_one(&tok, 1));
        Py_END_ALLOW_THREADS
        if (rc != 0) {
            if (atomic_load(&self->cancel)) {
                goto cancelled;
            }
            cache_reset(self);
            PyErr_Format(PyExc_RuntimeError,
                         "the engine failed while generating (code %d)", rc);
            goto done;
        }
        self->cache[self->cache_len++] = tok;
        if (PyErr_CheckSignals() < 0) {
            goto done;
        }
    }
    /* A reply cut off by the token or context limit can end inside a
       multi-byte character; drop the incomplete bytes rather than emit a
       replacement character. */
    if (out.len > 0 && (reason[0] == 'l' || reason[0] == 'c')) {   /* "length", "context" */
        Py_ssize_t back = 0;
        while (back < 4 && out.len - back > 0) {
            unsigned char c = (unsigned char)out.data[out.len - 1 - back];
            if ((c & 0xC0) == 0x80) {          /* continuation byte: look further back */
                back++;
                continue;
            }
            if (c >= 0xC0) {                   /* a lead byte: complete only if enough bytes follow */
                Py_ssize_t need = c >= 0xF0 ? 4 : c >= 0xE0 ? 3 : 2;
                if (back + 1 < need) {
                    out.len = out.len - 1 - back;
                    out.data[out.len] = '\0';
                }
            }
            break;
        }
    }
    ok = 1;
    goto done;

cancelled:
    cache_reset(self);
    PyErr_SetString(PyExc_RuntimeError,
                    "generation cancelled: the interpreter is exiting");

done:
    if (smpl != NULL) {
        llama_sampler_free(smpl);
    }
    if (ok) {
        PyObject *text = PyUnicode_DecodeUTF8(out.data ? out.data : "", out.len, "replace");
        if (text != NULL) {
            result = make_result(text, reason, n_prompt, n_gen);
        }
    }
    PyMem_Free(out.data);
    PyMem_Free(prompt);
    PyMem_Free(stops);
    Py_XDECREF(stop_keep);
    return result;

fail_stops:
    PyMem_Free(stops);
    Py_XDECREF(stop_keep);
    return NULL;
}

static PyObject *
Model_generate(PyObject *op, PyObject *args, PyObject *kwds)
{
    ModelObject *self = (ModelObject *)op;
    if (check_open(self) < 0) {
        return NULL;
    }
    /* Mark the model in use before anything else runs: argument conversion
       can execute Python code (an __index__, an iterator), and another thread
       must not be able to close the model, or start a second call, meanwhile. */
    self->busy = 1;
    PyObject *result = generate_impl(self, args, kwds);
    self->busy = 0;
    return result;
}

/* ---- attributes ------------------------------------------------------- */

static PyObject *
Model_get_n_ctx(PyObject *op, void *closure)
{
    return PyLong_FromLong(((ModelObject *)op)->n_ctx);
}

static PyObject *
Model_get_n_ctx_train(PyObject *op, void *closure)
{
    return PyLong_FromLong(((ModelObject *)op)->n_ctx_train);
}

static PyObject *
Model_get_n_vocab(PyObject *op, void *closure)
{
    return PyLong_FromLong(((ModelObject *)op)->n_vocab);
}

static PyObject *
Model_get_path(PyObject *op, void *closure)
{
    return Py_NewRef(((ModelObject *)op)->path);
}

static PyObject *
Model_get_closed(PyObject *op, void *closure)
{
    return PyBool_FromLong(((ModelObject *)op)->model == NULL);
}

static PyGetSetDef Model_getset[] = {
    {"n_ctx", Model_get_n_ctx, NULL, "context size in tokens", NULL},
    {"n_ctx_train", Model_get_n_ctx_train, NULL,
     "context size the model was trained with", NULL},
    {"n_vocab", Model_get_n_vocab, NULL, "vocabulary size", NULL},
    {"path", Model_get_path, NULL, "the model file", NULL},
    {"closed", Model_get_closed, NULL, "True once close() has run", NULL},
    {NULL}
};

PyDoc_STRVAR(model_doc,
"Model(path, *, n_ctx=8192, n_gpu_layers=-1)\n"
"\n"
"A loaded GGUF model with one context.  n_gpu_layers=-1 puts every layer on\n"
"the GPU.  Raises FileNotFoundError for a missing file and ValueError for a\n"
"file that is not a loadable GGUF model.");

PyDoc_STRVAR(tokenize_doc,
"tokenize(text, add_bos=True, special=False) -> list[int]\n"
"\n"
"Token ids for text (str or bytes).  add_bos adds the beginning-of-sequence\n"
"token if the model wants one; special parses special-token text such as\n"
"'<turn|>' as the token itself.");

PyDoc_STRVAR(generate_doc,
"generate(prompt, *, max_tokens=None, temperature=0.8, top_p=0.95, top_k=40,\n"
"         min_p=0.05, stop=(), seed=None) -> (text, stop_reason)\n"
"\n"
"Complete a prompt.  A str prompt is tokenized with special tokens parsed and\n"
"no token added, so a beginning-of-sequence token must be in the text.  A\n"
"prompt can instead be a sequence of token ids and (text, special) pairs;\n"
"text is tokenized on its own, parsing special-token text only if special is\n"
"true, so untrusted content can be passed as plain text.\n"
"temperature=0 is greedy.  stop is a string or sequence of strings;\n"
"the text ends before the first one found.  stop_reason is 'eos' (an\n"
"end-of-generation token), 'stop' (a stop string), 'length' (max_tokens) or\n"
"'context' (the context is full).  The result also has prompt_tokens and\n"
"completion_tokens.  Text already in the engine's cache from the previous\n"
"call is not processed again.");

static PyMethodDef Model_methods[] = {
    {"close", Model_close, METH_NOARGS, "Free the model now."},
    {"tokenize", (PyCFunction)(void (*)(void))Model_tokenize,
     METH_VARARGS | METH_KEYWORDS, tokenize_doc},
    {"generate", (PyCFunction)(void (*)(void))Model_generate,
     METH_VARARGS | METH_KEYWORDS, generate_doc},
    {"tokenize_prompt", Model_tokenize_prompt, METH_O,
     "tokenize_prompt(prompt) -> list[int]: the tokens generate() would use for a prompt "
     "(a str, or a sequence of token ids and (text, special) pairs)."},
    {"control_tokens", Model_control_tokens, METH_NOARGS,
     "control_tokens() -> list[(id, text)]: the vocabulary entries with the CONTROL attribute."},
    {"detokenize", Model_detokenize, METH_O,
     "detokenize(ids) -> str: the text of token ids, control tokens written out."},
    {"metadata", Model_metadata, METH_O,
     "metadata(key) -> str | None: a GGUF metadata value as a string."},
    {"__enter__", Model_enter, METH_NOARGS, NULL},
    {"__exit__", Model_exit, METH_VARARGS, NULL},
    {NULL}
};

static PyType_Slot Model_slots[] = {
    {Py_tp_doc, (void *)model_doc},
    {Py_tp_new, Model_new},
    {Py_tp_dealloc, Model_dealloc},
    {Py_tp_traverse, Model_traverse},
    {Py_tp_repr, Model_repr},
    {Py_tp_methods, Model_methods},
    {Py_tp_getset, Model_getset},
    {0, NULL}
};

static PyType_Spec Model_spec = {
    .name = "_ophis_llm.Model",
    .basicsize = sizeof(ModelObject),
    .flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC | Py_TPFLAGS_IMMUTABLETYPE,
    .slots = Model_slots,
};

/* ---- module functions ------------------------------------------------- */

static PyObject *
mod_devices(PyObject *module, PyObject *Py_UNUSED(ignored))
{
    ensure_backend();
    size_t n = ggml_backend_dev_count();
    PyObject *list = PyList_New(0);
    if (list == NULL) {
        return NULL;
    }
    for (size_t i = 0; i < n; i++) {
        ggml_backend_dev_t dev = ggml_backend_dev_get(i);
        const char *kind;
        switch (ggml_backend_dev_type(dev)) {
        case GGML_BACKEND_DEVICE_TYPE_CPU: kind = "cpu"; break;
        case GGML_BACKEND_DEVICE_TYPE_GPU: kind = "gpu"; break;
        case GGML_BACKEND_DEVICE_TYPE_IGPU: kind = "igpu"; break;
        case GGML_BACKEND_DEVICE_TYPE_ACCEL: kind = "accel"; break;
        default: kind = "other"; break;
        }
        size_t mem_free = 0, mem_total = 0;
        ggml_backend_dev_memory(dev, &mem_free, &mem_total);
        PyObject *d = Py_BuildValue(
            "{s:s,s:s,s:s,s:K,s:K}",
            "name", ggml_backend_dev_name(dev),
            "description", ggml_backend_dev_description(dev),
            "type", kind,
            "memory_total", (unsigned long long)mem_total,
            "memory_free", (unsigned long long)mem_free);
        if (d == NULL || PyList_Append(list, d) < 0) {
            Py_XDECREF(d);
            Py_DECREF(list);
            return NULL;
        }
        Py_DECREF(d);
    }
    return list;
}

PyDoc_STRVAR(devices_doc,
"devices() -> list[dict]\n"
"\n"
"The compute devices the engine can use, each a dict with name, description,\n"
"type ('cpu', 'gpu', 'igpu', 'accel' or 'other'), memory_total and\n"
"memory_free (bytes).");

static PyObject *
mod_close_all(PyObject *module, PyObject *Py_UNUSED(ignored))
{
    /* Called at interpreter exit.  A call running in another thread (a daemon
       thread, say) is asked to stop, and given up to five seconds to do so
       with the GIL released; freeing the model under it, or letting the
       process exit while the engine is mid-decode, aborts in the GPU
       teardown.  Then every model still open is freed. */
    int any_busy = 0;
    for (ModelObject *m = open_models; m != NULL; m = m->next) {
        if (m->busy) {
            atomic_store(&m->cancel, 1);
            any_busy = 1;
        }
    }
    for (int waited = 0; any_busy && waited < 100; waited++) {
        Py_BEGIN_ALLOW_THREADS
        struct timespec ts = {0, 50 * 1000 * 1000};
        nanosleep(&ts, NULL);
        Py_END_ALLOW_THREADS
        any_busy = 0;
        for (ModelObject *m = open_models; m != NULL; m = m->next) {
            if (m->busy) {
                any_busy = 1;
            }
        }
    }
    while (open_models != NULL) {
        ModelObject *m = open_models;
        if (m->busy) {
            /* it did not stop in time; leave it rather than free it in use */
            registry_remove(m);
            continue;
        }
        model_release(m);
    }
    Py_RETURN_NONE;
}

static PyObject *
mod_engine_info(PyObject *module, PyObject *Py_UNUSED(ignored))
{
    return PyUnicode_FromString(llama_print_system_info());
}

static PyMethodDef module_methods[] = {
    {"devices", mod_devices, METH_NOARGS, devices_doc},
    {"system_info", mod_engine_info, METH_NOARGS,
     "system_info() -> str: the engine's description of this CPU and backends."},
    {"_close_all", mod_close_all, METH_NOARGS,
     "Close every open model (registered with atexit)."},
    {NULL}
};

static PyStructSequence_Field result_fields[] = {
    {"text", "the generated text"},
    {"stop_reason", "'eos', 'stop', 'length' or 'context'"},
    {"prompt_tokens", "tokens in the prompt"},
    {"completion_tokens", "tokens generated"},
    {NULL}
};

static PyStructSequence_Desc result_desc = {
    "_ophis_llm.GenerateResult",
    "The result of Model.generate: (text, stop_reason), with token counts.",
    result_fields,
    2,
};

static int
module_exec(PyObject *module)
{
    /* The types are made once and reused if the module is imported again
       (after being dropped from sys.modules), so re-importing leaks nothing
       and the exit handler is registered once. */
    if (Model_Type == NULL) {
        Model_Type = (PyTypeObject *)PyType_FromModuleAndSpec(module, &Model_spec, NULL);
        if (Model_Type == NULL) {
            return -1;
        }
    }
    if (PyModule_AddType(module, Model_Type) < 0) {
        return -1;
    }
    if (Result_Type == NULL) {
        Result_Type = PyStructSequence_NewType(&result_desc);
        if (Result_Type == NULL) {
            return -1;
        }
    }
    if (PyModule_AddType(module, Result_Type) < 0) {
        return -1;
    }
    if (atexit_registered) {
        return 0;
    }
    /* Close open models before the interpreter, and with it the C runtime
       and the GPU device, goes away. */
    PyObject *atexit_mod = PyImport_ImportModule("atexit");
    if (atexit_mod == NULL) {
        return -1;
    }
    PyObject *closer = PyObject_GetAttrString(module, "_close_all");
    PyObject *res = closer == NULL ? NULL
                  : PyObject_CallMethod(atexit_mod, "register", "O", closer);
    Py_XDECREF(closer);
    Py_DECREF(atexit_mod);
    if (res == NULL) {
        return -1;
    }
    Py_DECREF(res);
    atexit_registered = 1;
    return 0;
}

static PyModuleDef_Slot module_slots[] = {
    {Py_mod_exec, module_exec},
    {Py_mod_multiple_interpreters, Py_MOD_MULTIPLE_INTERPRETERS_NOT_SUPPORTED},
    /* Models are guarded by the GIL; free-threaded builds are not supported. */
    {Py_mod_gil, Py_MOD_GIL_USED},
    {0, NULL}
};

static struct PyModuleDef module_def = {
    PyModuleDef_HEAD_INIT,
    .m_name = "_ophis_llm",
    .m_doc = "A thin wrapper over the llama.cpp engine, used by the ophis library.",
    .m_size = 0,
    .m_methods = module_methods,
    .m_slots = module_slots,
};

PyMODINIT_FUNC
PyInit__ophis_llm(void)
{
    return PyModuleDef_Init(&module_def);
}
