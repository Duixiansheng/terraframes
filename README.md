# TerraFrames

**把不同日期、坐标系和分辨率的 GeoTIFF 批量对齐到同一张参考图，再按月生成均值与有效观测次数。**

[**下载 Windows x64 便携版（内含 7 张样例）**](https://github.com/Duixiansheng/terraframes/releases/download/v5.0.0/terraframes-v5.0.0-windows-x64.zip) · [快速开始](#quick-start) · [版本记录](https://github.com/Duixiansheng/terraframes/releases) · [QGIS 插件预览](https://github.com/Duixiansheng/terraframes/tree/qgis-plugin-preview/qgis_plugin)

![TerraFrames 实跑样例：裁切输入、统一格网后的结果和五月有效观测次数图](docs/images/demo-workflow.png)

上图来自发布包内的合成样例：左边是裁切过的原图，中间是对齐到参考格网的结果，右边是月度有效观测次数。无覆盖的区域没有被当成有效数据。

<a id="quick-start"></a>

## 快速开始

1. **解压并打开** `TerraFrames.exe`，进入「批处理工作台」。使用包内的 `demo` 文件夹，参考图选 `20240101_reference.tif`，输出选一个新的文件夹。
2. **先盘点，再对齐。** 选「快速盘点」生成 CSV，再选「批量对齐」。对齐后的 7 张 GeoTIFF 在输出目录的 `aligned/` 下。用同一目录、同一参数再跑一次，工作台会显示复用项。
3. **生成月度合成。** 选择「月度合成」，输入仍然选原始 `demo`，为合成另选输出目录，波段填 `1`。每月一张双波段 GeoTIFF；波段 1 是有效像元均值，波段 2 是有效观测次数。

**想用命令行？** 在源码目录执行下面的命令。只用内置合成影像，不需要下载遥感数据：

```sh
python -m pip install -r requirements.txt
python make_demo.py demo
python inventory.py demo demo/20240101_reference.tif inventory.csv
python batch_processing.py demo demo/20240101_reference.tif aligned-output --workers 4 --memory-mib 512
python temporal.py demo demo/20240101_reference.tif monthly-output --band 1
```

用发布包里的 7 张样例实测：盘点 7 张、对齐 7 张、重跑复用 7 张、合成 7 个月份。对齐与月度产物的坐标系、范围和像元格网与参考图一致。

> 上面的下载是 Windows 桌面版，不是 QGIS 插件。QGIS 版仍是预览，官方插件库暂未提供公开版本。

## 主要功能

### 盘点影像

快速盘点读取文件头，检查坐标系、像元尺寸、格线、范围和无效值声明，并输出 CSV。样片册可按日期查看和放大缩略图，查看 NoData 覆盖和内容平移抽查结果。

### 统一格网

选择参考影像，也可用参考像元坐标裁切一个矩形窗口。系统按 GeoTIFF 块读写，支持最近邻、双线性和平均重采样。网格已经匹配且源影像完整覆盖目标时，直接读对应窗口，跳过重投影。输出是分块 GeoTIFF，以 NaN 标记无效像元，保留数值比例和偏移元数据。

### 并行运行与续跑

不同影像可并行处理；工作内存预算会限制并行数和 GDAL 块缓存。输出可选择 DEFLATE 压缩或无压缩。任务完成后记录源文件和相关文件的大小、修改时间、目标格网与参数。使用相同输出目录重跑时，可复用输入和产物记录一致的任务。缺失产物会重算，失败项写入 `alignment-report.json`。文件指纹用于快速续跑，采用文件属性校验。

### 生成月度合成

根据影像采集日期或文件名分月，选择一个有相同物理含义的波段。逐块计算有效值均值和观测次数，输出到同一个双波段 GeoTIFF。应用源数据的比例与偏移；单位不一致时报告失败。未识别日期的影像列入报告。有效值按照源数据的 NoData 和掩膜判断。大月份分组归并，中间文件暂存在输出盘。

## 性能实测

在本机用 12 张合成双波段 1024 × 1024 GeoTIFF 做两轮对齐。其中 6 张可直接读窗，6 张需双线性重采样，输出启用 DEFLATE。两轮交换先跑串行或并行的顺序。

| 运行方式 | 中位耗时 |
| --- | ---: |
| 单工人 | 9.89 秒 |
| 4 个并行工人 | 2.80 秒 |
| 复用全部 12 个已有结果 | 0.11 秒 |

两种并行配置的输出逐块、逐像元一致。这个样本中，4 工人约快 3.54 倍。完整数据见 [基准结果](benchmark-reference.json)。

## 更多命令

打开桌面界面需要带 Tk 的 Python。可对单张图执行对齐，或在独立目录重跑性能测试：

```sh
python desktop.py demo
python grid_processing.py demo/20240201_half_pixel_grid.tif demo/20240101_reference.tif aligned-scene.tif
python benchmark.py demo demo/20240101_reference.tif bench-scratch --workers 4 --rounds 2
```

源影像以只读方式打开。工作内存是调度预算，实际峰值还受源文件块结构、驱动和预览影响。并行收益取决于压缩、重采样、磁盘和输入大小。
