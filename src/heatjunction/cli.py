import argparse
import json
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory

from .desk import ExchangeDesk
from .gateway import serve
from .schema import ContractError


ROOT = Path(__file__).resolve().parents[2]
SAMPLES = ROOT / 'sample_data' / 'heat_interchange_register.json'
LOOKUP = 'find-junction'
EXPERIMENT = True


def read_input(path):
    if path == '-':
        return json.load(sys.stdin)
    return json.loads(Path(path).read_text(encoding='utf-8'))


def deliver(value):
    print(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False))


def trace_case(desk, sample):
    first = desk.publish(sample['seed'])
    normal = desk.lookup(sample['demand'])
    damaged = desk.publish(sample['change'])
    degraded = desk.lookup(sample['degraded'])
    if EXPERIMENT and sample.get('feedback'):
        observation = sample['feedback'] | {'exposure': degraded['request']}
        outcome = desk.feedback(observation)
    else:
        outcome = None
    receipt = desk.publish(sample['restore'])
    restored = desk.lookup(sample['recheck'])
    return {'installation': first, 'normal': normal, 'change': damaged, 'degraded': degraded,
            'feedback': outcome, 'restore': receipt, 'recheck': restored, 'journal': desk.status()}


def parse_cli(argv):
    parser = argparse.ArgumentParser(prog='heatjunction', description='园区余热接入目录发布')
    parser.add_argument('--db', default=os.getenv('DESK_DATABASE', 'state/heatjunction.sqlite3'))
    commands = parser.add_subparsers(dest='action', required=True)
    daemon = commands.add_parser('serve', help='启动 HTTP 接口')
    daemon.add_argument('--host', default='127.0.0.1')
    daemon.add_argument('--port', type=int, default=8000)
    daemon.add_argument('--gateway', default=ROOT / 'configs' / 'demo-access.json')
    initializer = commands.add_parser('seed', help='导入随附业务样本')
    initializer.add_argument('--sample', default=SAMPLES)
    publish = commands.add_parser('publish', help='导入增量变更或撤回版本')
    publish.add_argument('input', help='变更 JSON 路径或 -')
    query = commands.add_parser(LOOKUP, help='生成业务结果')
    query.add_argument('input', help='查询 JSON 路径或 -')
    commands.add_parser('status', help='查看当前版本和发布记录')
    demonstrator = commands.add_parser('demo', help='独立演示初始版本、降级和回滚')
    demonstrator.add_argument('--sample', default=SAMPLES)
    if EXPERIMENT:
        feedback = commands.add_parser('feedback', help='提交入口实测回执')
        feedback.add_argument('input', help='回执 JSON 路径或 -')
    return parser.parse_args(argv)


def main(argv=None):
    args = parse_cli(argv)
    try:
        if args.action == 'serve':
            serve(args.host, args.port, args.db, args.gateway)
            return 0
        if args.action == 'demo':
            with TemporaryDirectory(prefix='heatjunction-') as temp:
                deliver(trace_case(ExchangeDesk(Path(temp) / 'case.sqlite3'), read_input(args.sample)))
            return 0
        desk = ExchangeDesk(args.db)
        if args.action == 'seed':
            data = desk.publish(read_input(args.sample)['seed'])
        elif args.action == 'publish':
            data = desk.publish(read_input(args.input))
        elif args.action == LOOKUP:
            data = desk.lookup(read_input(args.input))
        elif args.action == 'status':
            data = desk.status()
        else:
            data = desk.feedback(read_input(args.input))
        deliver(data)
        return 0
    except ContractError as error:
        print(json.dumps({'error': {'code': error.code, 'detail': str(error)}}, ensure_ascii=False), file=sys.stderr)
        return 2
    except (OSError, ValueError, KeyError, sqlite3.Error) as error:
        print(json.dumps({'error': {'code': 'input_or_storage', 'detail': str(error)}}, ensure_ascii=False), file=sys.stderr)
        return 2
