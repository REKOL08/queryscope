"""Huella de una consulta: la misma forma de SQL con distintos valores da la misma huella."""

from __future__ import annotations

import hashlib
import re

_COMMENT = re.compile(r"--[^\n]*|/\*.*?\*/", re.DOTALL)
_STRING = re.compile(r"'(?:[^']|'')*'")
_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:\.\d+)?(?![\w.])")
_IN_LIST = re.compile(r"\(\s*\?(?:\s*,\s*\?)*\s*\)")


def strip_literals(sql: str) -> str:
    sql = _COMMENT.sub(" ", sql)
    sql = _STRING.sub("?", sql)
    sql = _NUMBER.sub("?", sql)
    return sql


def normalize(sql: str) -> str:
    sql = strip_literals(sql)
    sql = _IN_LIST.sub("(?)", sql)
    sql = " ".join(sql.split()).rstrip(";").strip()
    return sql.lower()


def fingerprint(sql: str) -> str:
    return hashlib.sha1(normalize(sql).encode("utf-8")).hexdigest()[:12]
