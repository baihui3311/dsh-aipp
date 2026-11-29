# -*- coding: utf-8 -*-
"""清除保留模型中对已删表的 FK 引用。"""
import os

os.chdir(os.path.join(os.path.dirname(__file__), '..', 'backend', 'app', 'models'))

for fname in ['datasource.py', 'artifact.py', 'scope.py', 'org.py']:
    s = open(fname, encoding='utf-8').read()
    orig = s
    s = s.replace('ForeignKey("sys_user.id"), default=None', 'default=None')
    s = s.replace('ForeignKey("sys_user.id")', '')
    s = s.replace('ForeignKey("chat_session.id")', '')
    s = s.replace('ForeignKey("chat_message.id"), default=None', 'default=None')
    s = s.replace('mapped_column(BigInteger, , default=None', 'mapped_column(BigInteger, default=None')
    s = s.replace('mapped_column(, default=None', 'mapped_column(default=None')
    s = s.replace('mapped_column(BigInteger, )', 'mapped_column(BigInteger)')
    if 'ForeignKey(' not in s:
        s = s.replace('ForeignKey, ', '').replace(', ForeignKey', '')
    if s != orig:
        open(fname, 'w', encoding='utf-8').write(s)
        print(f'patched {fname}')
    else:
        print(f'no change {fname}')
