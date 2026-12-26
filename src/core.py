import csv
import io
import json
import re
from xml.parsers.expat import ExpatError

import tomli
import tomli_w
import xmltodict
import yaml

MAX_CHARS = 2_000_000
FORMATS = ('json', 'jsonl', 'csv', 'xml', 'yaml', 'toml')
DELIMS = {'comma': ',', 'semicolon': ';', 'tab': '\t', 'pipe': '|'}
INT_RE = re.compile(r'^-?(0|[1-9][0-9]*)$')
FLOAT_RE = re.compile(r'^-?(0|[1-9][0-9]*)\.[0-9]+$')
NAME_RE = re.compile(r'^[A-Za-z_][A-Za-z0-9_.-]*$')


def _infer(v):
    if v is None:
        return ''
    if INT_RE.match(v):
        return int(v)
    if FLOAT_RE.match(v):
        return float(v)
    if v == 'true':
        return True
    if v == 'false':
        return False
    return v


def _parse(text, fmt, delim, infer):
    if fmt == 'json':
        return json.loads(text)
    if fmt == 'jsonl':
        return [json.loads(line) for line in text.splitlines() if line.strip()]
    if fmt == 'csv':
        reader = csv.DictReader(io.StringIO(text), delimiter=delim)
        rows = []
        for r in reader:
            r.pop(None, None)
            row = {}
            for k, v in r.items():
                if infer:
                    row[k] = _infer(v)
                else:
                    row[k] = '' if v is None else v
            rows.append(row)
        return rows
    if fmt == 'xml':
        if '<!ENTITY' in text.upper():
            raise ValueError('XML entity declarations are not allowed')
        return xmltodict.parse(text)
    if fmt == 'yaml':
        return yaml.safe_load(text)
    if fmt == 'toml':
        return tomli.loads(text)
    raise ValueError('unsupported format')


def _compact(v):
    return json.dumps(v, ensure_ascii=False, separators=(',', ':'))


def _flatten(v, prefix, out):
    if isinstance(v, dict):
        if not v and prefix:
            out[prefix] = ''
        for k, x in v.items():
            _flatten(x, f'{prefix}.{k}' if prefix else str(k), out)
    elif isinstance(v, list):
        out[prefix] = _compact(v)
    elif v is None:
        out[prefix] = ''
    elif isinstance(v, bool):
        out[prefix] = 'true' if v else 'false'
    else:
        out[prefix] = str(v)


def _records(obj):
    while isinstance(obj, dict) and len(obj) == 1:
        v = next(iter(obj.values()))
        if isinstance(v, (dict, list)):
            obj = v
        else:
            break
    items = obj if isinstance(obj, list) else [obj]
    rows = []
    for item in items:
        row = {}
        if isinstance(item, dict):
            _flatten(item, '', row)
        else:
            _flatten({'value': item}, '', row)
        rows.append(row)
    return rows


def _dump(obj, fmt, indent, delim, root):
    if fmt == 'json':
        if indent == 0:
            return _compact(obj)
        return json.dumps(obj, ensure_ascii=False, indent=indent)
    if fmt == 'jsonl':
        items = obj if isinstance(obj, list) else [obj]
        return '\n'.join(_compact(i) for i in items)
    if fmt == 'csv':
        rows = _records(obj)
        header = []
        for r in rows:
            for k in r:
                if k not in header:
                    header.append(k)
        out = io.StringIO()
        w = csv.writer(out, delimiter=delim, lineterminator='\n')
        w.writerow(header)
        for r in rows:
            w.writerow([r.get(h, '') for h in header])
        return out.getvalue().rstrip('\n')
    if fmt == 'xml':
        if isinstance(obj, dict) and len(obj) == 1 and not isinstance(next(iter(obj.values())), list):
            doc = obj
        elif isinstance(obj, list):
            doc = {root: {'item': obj}}
        else:
            doc = {root: obj}
        return xmltodict.unparse(doc, pretty=True, indent='  ', full_document=True)
    if fmt == 'yaml':
        return yaml.safe_dump(obj, sort_keys=False, allow_unicode=True).rstrip('\n')
    if fmt == 'toml':
        if isinstance(obj, list):
            obj = {'items': obj}
        if not isinstance(obj, dict):
            raise ValueError('TOML output needs an object or list at the top level')
        return tomli_w.dumps(obj).rstrip('\n')
    raise ValueError('unsupported format')


def run(data: dict) -> list[dict]:
    text = data.get('data')
    if not isinstance(text, str) or not text.strip():
        raise ValueError('"data" must be a non-empty string')
    if len(text) > MAX_CHARS:
        raise ValueError(f'"data" is longer than {MAX_CHARS} characters')
    src = data.get('fromFormat')
    dst = data.get('toFormat')
    if src not in FORMATS:
        raise ValueError('"fromFormat" must be one of: ' + ', '.join(FORMATS))
    if dst not in FORMATS:
        raise ValueError('"toFormat" must be one of: ' + ', '.join(FORMATS))
    indent = data.get('indent', 2)
    if isinstance(indent, bool) or not isinstance(indent, int) or not 0 <= indent <= 8:
        raise ValueError('"indent" must be an integer from 0 to 8')
    delim_name = data.get('csvDelimiter', 'comma')
    if delim_name not in DELIMS:
        raise ValueError('"csvDelimiter" must be one of: ' + ', '.join(DELIMS))
    infer = data.get('inferTypes', False)
    if not isinstance(infer, bool):
        raise ValueError('"inferTypes" must be true or false')
    root = data.get('xmlRootName', 'root')
    if not isinstance(root, str) or not NAME_RE.match(root):
        raise ValueError('"xmlRootName" must be a valid XML element name')
    delim = DELIMS[delim_name]
    try:
        obj = _parse(text, src, delim, infer)
    except (ValueError, yaml.YAMLError, ExpatError, csv.Error) as e:
        raise ValueError(f'Could not parse input as {src}: {e}')
    try:
        obj = json.loads(json.dumps(obj, default=str))
        output = _dump(obj, dst, indent, delim, root)
    except (TypeError, ValueError, AttributeError, KeyError) as e:
        raise ValueError(f'Could not convert to {dst}: {e}')
    records = len(obj) if isinstance(obj, list) else 1
    return [{'output': output, 'fromFormat': src, 'toFormat': dst, 'records': records, 'characters': len(output)}]
