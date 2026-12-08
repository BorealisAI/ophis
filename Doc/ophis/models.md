# Using another model

Ophis comes with Gemma-4-12B and has been tried with nothing else. The model
is a replaceable part all the same, in two ways. The
[README](../../README.rst) has the rest of Ophis.

## Another model file

`OPHIS_MODEL`, or `-X ophis_model=PATH`, names a file in GGUF format to load
in place of the default:

```sh
OPHIS_MODEL=/path/to/another-gemma.gguf ophis app.py
```

The prompts stay in Gemma's format, so this suits another Gemma file, a
smaller one for example.

## Another model altogether

`ophis.runtime.use_model` sets the model that the whole runtime uses. For
`posit`, the object needs one method, `chat`: it takes a chat transcript and
returns text that holds one fenced block of Python. The model below is a
stand-in that always gives the same answer; a real one would call your model
there.

```python
import ophis.runtime


class MyModel:
    name = "my-model"

    def chat(self, messages, max_tokens=1024, temperature=0.4):
        # `messages` is a list of {"role": ..., "content": ...}.
        return "```python\nlen(words)\n```"


ophis.runtime.use_model(MyModel())

words = ["a", "b", "c"]
count: int = posit "how many words there are" given words
print(count)
```

This prints `3`, and Gemma is never loaded.

What each tool asks of the object:

- `posit` and live healing need only `chat`.
- Smart errors ask more: a `step` method that can answer with a call to a
  tool. `Lib/ophis/harness/model.py` shows what it takes and returns.

The answers are still checked by the same gates whichever model gives them.

## Your own code in place of the model

`OPHIS_BRAIN=module:callable` goes one step further for `posit`: it replaces
the part that writes the prompt and reads the answer, not only the model. The
callable is called with no arguments and returns a *brain*: an object with a
`name` and a method `decide(point)`, which is given the intent and the context
of one `posit` and returns Python source that computes the value. The sections
"The brain" and "The default brain and `OPHIS_BRAIN`" of
`Doc/library/ophis.rst` have the details.
