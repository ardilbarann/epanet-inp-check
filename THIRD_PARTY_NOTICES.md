# Third-Party Notices

`epanet-inp-check` is distributed under the MIT License (see `LICENSE`). It
incorporates behavioural restatements and depends on open-source software whose
notices are reproduced below.

## Open Water Analytics EPANET (MIT License)

The Python tokenisation and prefix-matching semantics in
`src/epanet_inp_check/epanet_tokens.py` (`epanet_option_tokens`,
`epanet_match`, and EPANET 2.2 keyword prefix tables) restate the lexical
behaviour of EPANET 2.2 (`input2.c` `gettokens()` / `match()` and `text.h`),
verified empirically against the Open Water Analytics EPANET 2.2.0 shared
library. No C source code from EPANET is bundled in this package.

```text
MIT License

Copyright (c) Open Water Analytics

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

## Pydantic (MIT License)

`epanet-inp-check` depends at runtime on Pydantic (`pydantic>=2.0`), licensed
under the MIT License, Copyright (c) 2017 to present Samuel Colvin and other
contributors.

## Optional Test Dependencies

The optional `[engine]` extra installs WNTR (Water Network Tool for Resilience,
Revised BSD License, Sandia National Laboratories), which bundles Open Water
Analytics EPANET shared libraries used strictly for optional differential tests.
