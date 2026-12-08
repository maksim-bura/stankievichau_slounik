from PySide6.QtCore import Qt
from PySide6.QtGui import QTextBlockFormat, QTextCursor


def justify_document(document):
    cursor = QTextCursor(document)
    cursor.select(QTextCursor.SelectionType.Document)
    block_format = QTextBlockFormat()
    block_format.setAlignment(Qt.AlignmentFlag.AlignJustify)
    cursor.beginEditBlock()
    try:
        cursor.mergeBlockFormat(block_format)
    finally:
        cursor.endEditBlock()
