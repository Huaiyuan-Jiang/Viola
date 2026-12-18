"""把剪辑页提交的完整时间线和成员的编辑存进同一份历史。"""
import errno
import hashlib
from pathlib import Path

from . import history, live, ops, saved_review, word_files
from .main import Bad, DIR, BACKUP


def _write(root, file, text, base, backup, current):
    if not isinstance(text, str) or not isinstance(file, str):
        raise Bad(word_files.UNSAFE)
    name, rel, path = history._episode(root, file, False)
    if rel != file:
        raise Bad(word_files.UNSAFE)
    data = text.encode('utf8')
    if len(data) > history.LIMIT:
        raise Bad('这份时间线超过了剪辑页能打开的 64 MB。请先拆成几集。')
    history._doc(data, name)
    with saved_review.pin(root):
        (root / DIR).mkdir(exist_ok=True)
        folder = word_files.checked(root, DIR, True)[0]
        with saved_review.pin(folder), history._lock(root, name):
            history._episode(root, file, False)
            ops.guard(root, name, {'seat': 'owner'}, (), False)
            before = word_files.read(root, rel, history.LIMIT) if path.exists() else None
            if (None if before is None else hashlib.sha1(before).hexdigest()) != base:
                return dict(conflict=True)
            if not current():
                raise Bad('项目或集已变化，请重新选择。')
            if before is not None and backup:
                # 「留我的」允许用户在另存损坏的磁盘原文后修复这一集。坏文件不列为可恢复版本。
                saved_review.relative(backup, BACKUP, '.json')
                if word_files.read(root, backup, history.LIMIT) != before:
                    raise Bad('项目或集已变化，请重新选择。')
                try:
                    history._doc(before, name)
                except (Bad, RecursionError):
                    if word_files.read(root, rel, history.LIMIT) != before or not current():
                        return dict(conflict=True)
                    live.save(path, data)
                    return dict(saved=True)
            history.save(path, data, creating=before is None,
                         expected=history._id(before) if before is not None else None)
    return dict(saved=True)


def save(folder, request, current):
    try:
        root = word_files.root(Path(folder))
        if not isinstance(request, dict) or not current():
            raise Bad('项目或集已变化，请重新选择。')
        return _write(root, request.get('file'), request.get('text'), request.get('base'),
                      request.get('backup'), current)
    except live.Busy:
        return dict(code='EBUSY')
    except Bad as error:
        return dict(message=str(error))
    except OSError as error:
        code = 'EPERM' if getattr(error, 'winerror', 0) in (5, 32, 33) else errno.errorcode.get(error.errno)
        return dict(code=code or 'EIO')
    except (ValueError, TypeError, OverflowError, RecursionError):
        return dict(message=word_files.UNSAFE)
