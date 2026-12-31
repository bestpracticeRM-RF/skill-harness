"""Единый диапазон версии скилла и записи журнала."""

VERSION_MAX = 9223372036854775807
VERSION_ERROR = "поле version: нужно целое число от 1 до 9223372036854775807"


def valid_version(value):
    return type(value) is int and 1 <= value <= VERSION_MAX
