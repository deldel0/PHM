"""
File        : getDataFromServer.py
Author      : DOVE
Created     : 2026-12-23
Modified    : 2026-12-23
Version     : 1.0.0
Description : 從服務器實時提取40-B4個工位數據, 包括pass和fail的數據, 每行30 * 45 個數據輸出到txt文本文檔中
              類似ti_data.py文件提取出數據, 然後data_process.py負責將數據進行移動得到每行30 * 45.
              這個脚本只需要將數據提取出來, 表頭只寫在第一行, 

Change Log:
--------------------------------------------------
Date         Version    Description
2026-12-23   1.0.0      Initial release
--------------------------------------------------
"""


