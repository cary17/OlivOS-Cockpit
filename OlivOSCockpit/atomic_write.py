"""内部有界配置文件提交；路径和权限由窄入口注入，不能通过 MCP 直接调用。"""

import hashlib
import os
import secrets
import threading

from . import config, fs
from .contracts import MAX_FILE, ToolError

WRITE_LOCK = threading.Lock()
_TEMP_FLAGS = (os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, 'O_NOFOLLOW', 0)
               | getattr(os, 'O_CLOEXEC', 0))


def _identity(info):
    return ((info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns,
             info.st_nlink) + fs.permission_identity(info))


def _read_original(parent, name, limit=MAX_FILE):
    fd, kind = fs.open_rel(parent, name)
    try:
        info = fs.fstat(fd)
        if kind != 'file' or not fs.non_executable(info):
            raise ToolError('Only non-executable configuration files can be updated')
        if info.st_size > limit:
            raise ToolError('Configuration file is too large')
        raw, _, truncated = fs.read_fd(fd, limit)
        if truncated:
            raise ToolError('Configuration file is too large')
        raw.decode('utf-8', 'strict')
        if _identity(info) != _identity(fs.fstat(fd)):
            raise ToolError('Configuration file changed; read it again')
        return info, raw
    finally:
        fs.close(fd)


def _original(parent, name, limit=MAX_FILE):
    info, raw = _read_original(parent, name, limit)
    return info, hashlib.sha256(raw).hexdigest()


def _absent(parent, name):
    try:
        fs.stat_at(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return True
    return False


class _UnverifiedCommit(ToolError):
    """发布已执行，但不能确认最终状态。"""


_UNVERIFIED = ('Replacement may have completed but the final state could not be verified; '
               'read the file again and do not retry automatically')


def _verify_committed(parent, name, temp_fd, content, limit):
    """提交后核验（OPT-02）：重开最终路径，确认 inode 身份与完整内容。

    最终文件 dev/ino 必须与仍持有的暂存 fd 一致，完整内容 SHA 与本次提交
    一致；不与被替换的旧 inode 比较，也不比较 rename 前后的完整 stat 元组。
    成功只说明核验观察点的路径解析、inode 身份与读到的内容符合本次提交，
    不提供跨进程 CAS，也不承诺之后不被改写；失败不回滚、不清理外部对象。
    """
    try:
        current, revision = _original(parent, name, limit)
    except (ToolError, OSError, UnicodeError):
        return False
    try:
        owner = fs.fstat(temp_fd)
    except OSError:
        return False
    if (current.st_dev, current.st_ino) != (owner.st_dev, owner.st_ino):
        return False
    return revision == hashlib.sha256(content).hexdigest()


def replace(parent, name, content, expected, authorize, check,
            *, before_replace=None, temp_prefix='.cockpit-', limit=MAX_FILE):
    original = None
    if expected is None:  # 仅优先级入口允许按缺失状态无覆盖创建。
        if not _absent(parent, name):
            raise ToolError('Configuration file appeared; read it again')
    else:
        original, revision = _original(parent, name, limit)
        if revision != expected:
            raise ToolError('Configuration revision mismatch; read the complete file again')
    check()
    # 策略复核绑定同一目录句柄：authorize_rel 复核已开目录身份，拒绝父目录被按名替换。
    authorize(parent, name)
    temp = temp_prefix + secrets.token_hex(16) + '.tmp'
    temp_fd = None
    replaced = False
    try:
        authorize(parent, temp)
        temp_fd = fs.open_file(temp, _TEMP_FLAGS, 0o600, dir_fd=parent, directory=False)
        authorize(parent, temp)
        offset = 0
        while offset < len(content):
            written = fs.write(temp_fd, content[offset:])
            if written <= 0:
                raise ToolError('Configuration update failed safely')
            offset += written
        if original is not None:
            fs.preserve_permissions(temp_fd, original)
        fs.fsync(temp_fd)
        if original is not None:
            current, revision = _original(parent, name, limit)
            if _identity(original) != _identity(current) or revision != expected:
                raise ToolError('Configuration file changed; read it again')
        staged, staged_revision = _original(parent, temp, limit)
        if (_identity(staged) != _identity(fs.fstat(temp_fd))
                or staged_revision != hashlib.sha256(content).hexdigest()):
            raise ToolError('Configuration staging file changed')
        if before_replace is not None:
            before_replace()
        # 发布前的最后一次路径策略复核仍在同一目录句柄上；被换出的目录在此被拒绝。
        authorize(parent, name)
        check()
        if original is None:
            try:
                fs.link(temp, name, src_dir_fd=parent, dst_dir_fd=parent)
            except FileExistsError:
                raise ToolError('Configuration file appeared; nothing was overwritten') from None
            config._remove_temp(parent, temp, temp_fd)
        else:
            # shortcut: 最后复核与 replace 不是跨进程 CAS；需外部协作锁时再升级协议。
            fs.replace(temp, name, src_dir_fd=parent, dst_dir_fd=parent)
        # 提交后的失败不回滚，也不进入提交前清理分支。
        replaced = True
        try:
            fs.fsync(parent)
            durability = 'synced'
        except OSError:
            durability = 'unknown'
        if not _verify_committed(parent, name, temp_fd, content, limit):
            raise _UnverifiedCommit(_UNVERIFIED)
        return durability
    finally:
        if temp_fd is not None:
            try:
                if not replaced:
                    config._remove_temp(parent, temp, temp_fd)
            finally:
                fs.close(temp_fd)
