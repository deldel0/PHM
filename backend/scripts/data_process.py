"""將每個工作表的連續 30 行攤平成一行，窗口重疊 3 行。"""
from copy import copy
from pathlib import Path
from openpyxl import load_workbook, Workbook
from openpyxl.utils import get_column_letter

WINDOW = 30
OVERLAP = 3
STEP = WINDOW - OVERLAP
COLUMNS = 47
HEADER_ROWS = 2


def copy_cell(src, dst):
    dst.value = src.value
    if src.has_style:
        dst._style = copy(src._style)
    if src.number_format:
        dst.number_format = src.number_format
    if src.alignment:
        dst.alignment = copy(src.alignment)
    if src.protection:
        dst.protection = copy(src.protection)
    if src.hyperlink:
        dst._hyperlink = copy(src.hyperlink)
    if src.comment:
        dst.comment = copy(src.comment)


def reshape_excel(input_path, output_path):
    original = load_workbook(input_path)
    output = original  # 共用原檔樣式索引，避免跨工作簿樣式失效
    sources = list(original.worksheets)
    for source in sources:
        target = output.create_sheet(source.title + "_tmp")
        target.sheet_view.showGridLines = source.sheet_view.showGridLines
        target.freeze_panes = 'A3' if source.freeze_panes else None
        target.sheet_properties.pageSetUpPr = copy(source.sheet_properties.pageSetUpPr)
        # 第一、二行保留原表頭，對每個 47 列區塊重複一次。
        for block in range(WINDOW):
            for col in range(1, COLUMNS + 1):
                new_col = block * COLUMNS + col
                for row in range(1, HEADER_ROWS + 1):
                    copy_cell(source.cell(row, col), target.cell(row, new_col))
                old_letter = get_column_letter(col)
                new_letter = get_column_letter(new_col)
                old_dim = source.column_dimensions[old_letter]
                if old_dim.width is not None:
                    target.column_dimensions[new_letter].width = old_dim.width
                target.column_dimensions[new_letter].hidden = old_dim.hidden
        # 將原有跨欄合併區域逐塊平移，保留真正的「合併後置中」。
        for block in range(WINDOW):
            shift = block * COLUMNS
            for merged in source.merged_cells.ranges:
                if merged.min_row <= HEADER_ROWS and merged.max_row <= HEADER_ROWS and merged.max_col <= COLUMNS:
                    target.merge_cells(start_row=merged.min_row,
                                       start_column=merged.min_col + shift,
                                       end_row=merged.max_row,
                                       end_column=merged.max_col + shift)
        for row in range(1, HEADER_ROWS + 1):
            if source.row_dimensions[row].height:
                target.row_dimensions[row].height = source.row_dimensions[row].height

        # 根據實際有值的行判斷有效數據長度，忽略末尾空白行。
        last_data_row = HEADER_ROWS
        for row in source.iter_rows(min_row=HEADER_ROWS + 1, max_col=COLUMNS):
            if any(cell.value is not None for cell in row):
                last_data_row = row[0].row
        n = last_data_row - HEADER_ROWS
        groups = max(0, (n - WINDOW) // STEP + 1)
        for group in range(groups):
            start = HEADER_ROWS + 1 + group * STEP
            target_row = HEADER_ROWS + 1 + group
            for offset in range(WINDOW):
                for col in range(1, COLUMNS + 1):
                    copy_cell(source.cell(start + offset, col),
                              target.cell(target_row, offset * COLUMNS + col))
            if source.row_dimensions[start].height:
                target.row_dimensions[target_row].height = source.row_dimensions[start].height
        name = source.title
        output.remove(source)
        target.title = name
        print(f'{name}: {n} 行數據 -> {groups} 組，每組 {WINDOW*COLUMNS} 列')
    output.save(output_path)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('input', nargs='?', default='data.xlsx')
    parser.add_argument('output', nargs='?', default='data_轉換後.xlsx')
    args = parser.parse_args()
    reshape_excel(Path(args.input), Path(args.output))
