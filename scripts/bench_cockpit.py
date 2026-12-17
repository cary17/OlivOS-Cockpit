"""Run with Python 3.11. Synthetic inputs only; no loader, sockets or performance gates."""

import gc
import json
from pathlib import Path
from statistics import median
import sys
import timeit
import tracemalloc

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from OlivOSCockpit import files, protocol, raw, redaction, registry  # noqa: E402
from OlivOSCockpit.contracts import Outcome  # noqa: E402

KNOWN = ('OlivOS-' + 'Ab02' * 12,)


def measure(label, run, number=1, memory=False):
    run()
    times = timeit.repeat(run, number=number, repeat=5)
    print(f'{label}: {median(times) * 1000 / number:.4f} ms', end='')
    if memory:
        gc.collect()
        tracemalloc.start()
        try:
            run()
            print(f', peak {tracemalloc.get_traced_memory()[1] / 2**20:.2f} MiB', end='')
        finally:
            tracemalloc.stop()
    print()


def data_page(text):
    size = len(text.encode())
    data = dict(namespace='Demo', path='file.txt', size=size, content=text, sha256='0' * 64)
    page = files.DataPage(None, files._path_tag('Demo', 'file.txt'), (1, 2, size, 3, 4),
                          size, 0, None, True, True, None)
    body = protocol.result_body(1, protocol.tool_result(Outcome(data), ''))

    def encode():
        return protocol.encode_reply(body, False, known=KNOWN, page=page)

    reply = encode()
    result = json.loads(reply.body)['result']
    assert not reply.failed and not result['isError'] and len(reply.body) <= protocol.MAX_RESPONSE
    assert json.loads(result['content'][0]['text']) == result['structuredContent']
    assert text.startswith(result['structuredContent']['content']) and result['structuredContent']['content']
    return encode


def main():
    print(sys.version)
    measure('64 KiB ASCII', data_page('x' * 65536))
    measure('1 MiB ASCII', data_page('x' * 1048576), memory=True)
    measure('300 KiB CJK', data_page('示例' * 51200), memory=True)
    lines = ('Authorization: Bearer ' + 'a' * 41 + '\n') * 4096
    assert redaction.Cleaner(KNOWN).text(lines) == ('Authorization: ' + redaction.MARKER + '\n') * 4096
    measure('256 KiB header lines', lambda: redaction.Cleaner(KNOWN).text(lines))

    def tool_list():
        body = protocol.result_body(1, protocol.list_result(registry.TOOLS), True)
        return protocol.encode_reply(body, True, known=KNOWN)

    assert len(json.loads(tool_list().body)['result']['tools']) == len(registry.TOOLS)
    measure('Full tools/list', tool_list, 5)
    observer = raw.Observer(None, None)
    records = tuple((300 + i, {}, 32) for i in range(raw.MAX_RECORDS))
    observer._state = (records, len(records) * 32, observer._state[2])
    assert observer._purged(100) == observer._state
    measure('raw full unexpired', lambda: observer._purged(100), 2000)


if __name__ == '__main__':
    main()
