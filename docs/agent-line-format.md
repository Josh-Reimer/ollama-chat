# Agent Line Format

The model and the app exchange tools, calls and results as plain lines of text instead of
JSON. This is the only tool format, for every model. The code is in `src/alf.py`.

## Tools

Listed at the end of the system message, after short instructions. Each tool is shown as a
call with descriptions in place of the values, so a model can copy the block:

    ## web_search
    Search the web. Returns titles, addresses and excerpts.
    @call web_search
    query: <text. What to search for>
    max_results: <integer, optional. Number of results, 1 to 10>
    @end

## Calls

Written by the model. `@call` must start a line, after at most three spaces, and is
ignored inside Markdown code blocks.

    @call web_search
    query: Debian 13 codename
    max_results: 3
    @end

| Value | Written as |
|---|---|
| Text, number | Everything after the colon, without quotes or escaping |
| Yes or no | `yes`, `no` |
| Text with several lines | `<<WORD`, the lines, then `WORD` on a line of its own |
| List | The same name on several lines |
| Field of a record | `options.size: 3` |
| List of records | `guests.1.name: Ann`, `guests.2.name: Bo` |
| Empty list or record | `(none)` |

The app converts each value to the type that the tool declares. If that fails, the model
gets an explanation as the result and can try again. Anything the model writes after its
last `@end` is dropped, because it is usually an invented result.

Some models have their own function calling built in and use it regardless. Such calls are
not run. The model is told to write the block instead.

## Results

Sent by the app in a user message:

    @result web_search #4f2a91c0
    Debian “trixie” Release Information
    @end #4f2a91c0

The number is random, so text from a web page cannot pretend to end the result.

## What is still JSON

- The HTTP requests to Ollama and LM Studio, which accept nothing else. The model does not
  see them.
- The connection to MCP servers, whose protocol is JSON. Their tools are translated.
  Structured results are translated too. Other text is passed on as it is, because it may
  be the contents of a JSON file, which the model has to see exactly.
- The app's own database.

## Differences from native tool calling

- Works with any model, including ones without tool support.
- Results arrive in a user message, because models without tool support have no other
  place for them. Models may therefore trust text from tools more than they should.
- Models are not trained on this format.

## Results

Eight small tasks, each run twice, with stand-in tools: one call, two calls in sequence, a
script with quotes, a nested record, a list, an exact shell command, and no call at all.
JSON is the `main` branch. Two runs are too few to read much into small differences, and
the format was adjusted after a first round with six of these tasks.

| Model | Text: passed | JSON: passed | Text: prompt tokens | JSON: prompt tokens |
|---|---|---|---|---|
| deepseek-v4.1-flash:1214 (cloud) | 16/16 | 16/16 | 625 | 950 |
| gemma4:31b (cloud) | 16/16 | 16/16 | 676 | 676 |
| gpt-oss:120b (cloud) | 14/16 | 14/16 | 659 | 462 |
| gpt-oss:20b | 15/16 | 14/16 | 659 | 462 |
| qwen3:8b | 14/16 | 15/16 | 605 | 714 |
| mistral:7b | 7/16 | 6/16 | 690 | 723 |
| llama3.2:1b | 6/16 | 4/16 | 613 | 701 |
| qwen3:0.6b | 6/16 | 9/16 | 605 | 714 |

- gpt-oss often tries its built-in JSON calls first and has to be told to write the block.
  That made gpt-oss:20b about three times slower. It also sometimes writes `@call` in the
  middle of a line, where it is not recognized.
- Small models have trouble with either format.
