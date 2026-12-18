"""给答复入口的只读回执。标准输入只收本次任务与请托编号，不接收模型结论。"""
import json
from pathlib import Path
import sys

if __name__ == '__main__' and not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = Path(__file__).resolve().parent.name

from . import handover


def build(request):
    result = {'versions': [], 'ask': request.get('ask_id')}

    def capture(kind, **fields):
        result.update(versions=fields['versions'])

    result['line'], _ = handover.receipt(request, capture)
    return result


if __name__ == '__main__':
    sys.stdout.buffer.write(json.dumps(build(json.load(sys.stdin.buffer)), ensure_ascii=False).encode('utf8'))
