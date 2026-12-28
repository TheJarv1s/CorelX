# Универсальный адаптер CorelDRAW v26

Агенту нужны объекты, которые можно найти, изменить и снова измерить. CorelX работает с собственными многостраничными документами и отдельными копиями разрешённых шаблонов. Координаты отсчитываются от левого верхнего угла страницы в миллиметрах, кегль задаётся в пунктах, поворот в градусах. `shape_id` имеет смысл внутри конкретного документа. Агент получает идентификатор при создании объекта и передаёт его вместе с `doc_id` и текущей `revision`. Каждая успешная запись возвращает новую ревизию.

## Что открыто сейчас (1.0.0: 122 операции)

[Диагностика, редактирование готовых CDR, вылеты, PowerClip и детальный preflight](docs/roadmap-19.md).

### Цвет, растр и живые эффекты (1.0.0)

| Инструмент | Параметры и результат | API v26 |
|---|---|---|
| `set_spot_color` | Применяет цвет из фиксированной палитры (`fixed`: `palette_id`, `palette_index`), именованный плашечный цвет (`by_name`: `palette_identifier`, `spot_color_name`) или регистрационный цвет (`registration`) к заливке (`fill`), обводке (`outline`) или обоим каналам (`both`) с оттенком `tint` (0–100) и опциональной толщиной `outline_width_mm`. **Особенность v26.2 COM:** режим `by_name` ожидает GUID палитры CorelDRAW (`PaletteIdentifier`, например `fc6ccd74-10a8-4152-8901-a51facb47785` для PANTONE Coated), а не отображаемое название; для регистрационного цвета (тип 20) опциональные свойства палитры читаются с защитой, а ширина и цвет обводки задаются раздельно. | `App.CreateFixedColor` · `App.CreateSpotColorByName` · `App.CreateRegistrationColor` · `Fill.ApplyUniformFill` · `Outline.Color` |
| `set_fountain_transparency` | Применяет нативную градиентную прозрачность (`linear`, `radial`, `conical`, `square`) с параметрами `start_pct`, `end_pct`, `angle_deg`, `steps`, `edge_pad`, `midpoint`, `center_offset_x_pct`/`center_offset_y_pct`, режимом наложения `merge_mode` и областью `applied_to` (`fill`, `outline`, `both`) к вектору, тексту или встроенному растру. `MergeMode` и `AppliedTo` назначаются строго после `ApplyFountainTransparency`, поскольку CorelDRAW v26 сбрасывает их при создании прозрачности. | `Transparency.ApplyFountainTransparency` · `Transparency.MergeMode` · `Transparency.AppliedTo` |
| `adjust_color_tone` | Выполняет на месте тоновую коррекцию вектора, текста или встроенного растра в режиме `bci` (`brightness`, `contrast`, `intensity`), `hsl` (`hue`, `saturation`, `lightness`), `color_balance` (`cyan_red`, `magenta_green`, `yellow_blue`, диапазоны `shadows`/`midtones`/`highlights`, `preserve_luminance`) или `gamma`. `ApplyEffectBCI` вызывается позиционно из-за опечатки `Brighness` в `VGCoreAuto.tlb` v26.2. | `Shape.ApplyEffectBCI` · `Shape.ApplyEffectHSL` · `Shape.ApplyEffectColorBalance` · `Shape.ApplyEffectGamma` |
| `resample_bitmap` | Пересчитывает встроенный растр на месте по пиксельным размерам (`width_px`, `height_px`) и/или разрешению (`resolution_x_dpi`, `resolution_y_dpi`, `anti_alias`) в пределах бюджета 16 млн пикселей (связанные внешние растры отклоняются). Когда заданы только пиксельные размеры без DPI, адаптер восстанавливает исходные физические габариты и положение фигуры на странице. | `Bitmap.Resample` · `Shape.SetSize` · `Shape.SetPosition` |
| `convert_bitmap_mode` | Конвертирует встроенный растр на месте в цветовую модель `grayscale` (2), `rgb` (4), `cmyk` (5) или `lab` (7) с проверкой `Bitmap.Mode`. | `Bitmap.ConvertTo` |
| `trace_bitmap_copy` | Векторизует встроенный растр через PowerTRACE (`trace_type`, `smoothing`, `detail_level_percent`, `color_mode`, `palette_id`, `color_count`, `remove_background`, `remove_entire_back_color`) в редактируемые кривые с контролем бюджета фигур на странице; исходный растр всегда сохраняется (`DeleteOriginalObject = False`). | `Bitmap.Trace` · `TraceSettings.Finish` |
| `create_contour_effect` | Создаёт живой интерактивный контур (`direction`: `inside`, `outside`, `to_center`; `offset_mm`, `steps` 1–64, `blend_type`, `outline_color`, `fill_color`, `fill_color2`, `spacing_accel`, `color_accel`, `end_cap`, `corner_type`, `miter_limit`) на чистой векторной фигуре или фигурном тексте. Для `outside` проверяет границы страницы; сохранённые контурные группы (`kind=13`, наряду с тенями `kind=16`) поддерживаются в `Service.check_template`. **Особенность v26.2 COM:** в режиме `to_center` CorelDRAW сам вычисляет число шагов по геометрии и `offset_mm`, игнорируя переданный `steps`. | `Shape.CreateContour` · `EffectContour` |
| `set_lens_effect` | Создаёт, обновляет или снимает (`enabled: false`) живой эффект линзы (`magnify`, `fish_eye`, `wireframe`, `color_limit`, `color_add`, `invert`, `brighten`, `tinted_grayscale`, `heat_map`, `transparency`, `custom_color_map`) на векторной фигуре с настройкой `rate_or_magnification`, `color1`, `color2` и `color_map_palette`. | `Shape.CreateLens` · `Shape.ClearEffect` · `EffectLens` |

### Текст и типографика (0.9.0)

| Инструмент | Параметры и результат | API v26 |
|---|---|---|
| `fit_text_to_path` | Размещает редактируемый текст вдоль векторного контура (`path_id`: прямоугольник, эллипс, кривая или полигон) с настройкой `distance_from_path_mm`, `offset_mm`, `orientation`, `placement`, `vert_placement`, `place_on_other_side` и `quadrant` (для замкнутых контуров). Отклоняет PowerClip, связанные рамки и уже привязанный текст. | `Text.FitToPath` · `TextOnPath` |
| `convert_text_kind` | Конвертирует одиночный редактируемый текст между фигурным (`artistic`) и абзацным (`paragraph`), проверяя сохранение полной строки `Story.Text` (с нормализацией переводов строк). Отклоняет переполненный абзацный текст при переводе в `artistic`, связанные рамки, текст в контейнере и текст по контуру. | `Text.ConvertToArtistic` · `Text.ConvertToParagraph` |
| `format_text_range` | Форматирует диапазон символов `[start, end)` (0-индексация в Python, переводится в смещения UTF-16 для COM): `font`, `size_pt`, `bold`, `italic`, `underline`, `strikethru`, `case`, `position`, `char_spacing`, `range_kerning`, `fill`. Поддерживает проверку заливки на многострочных диапазонах. | `Text.Range` · `TextRange.Fill.ApplyUniformFill` |
| `set_paragraph_spacing` | Настраивает межстрочный интервал (`line_spacing_type`, `line_spacing`), отбивки `para_before`/`para_after` и отступы в мм (`first_line_indent_mm`, `left_indent_mm`, `right_indent_mm`) для всей истории или одного абзаца (`paragraph_index`, с 1). Отступы требуют абзацного текста; для многоабзацной истории обходит потерю параметров v26.2 при `-1.0`. | `TextRange.SetLineSpacing` · `TextRange.FirstLineIndent` · `LeftIndent` · `RightIndent` |
| `set_text_frame_alignment` | Задаёт вертикальное выравнивание (`top`, `center`, `bottom`, `full`) для одиночной абзацной текстовой рамки. | `TextFrame.VerticalAlignment` |
| `set_opentype_features` | Включает или отключает 4-символьные OpenType-теги (`features: {tag: state}`) на всей истории или диапазоне `[start, end)` с проверкой обратного чтения. **Ограничение v26.2 COM:** допустимость тегов проверяется глобально через `App.GetSupportedOpenTypeFeatures()`, без по-гарнитурной проверки наличия GSUB-таблицы в выбранном шрифте. | `App.GetSupportedOpenTypeFeatures` · `TextRange.SetOpenTypeFeature` · `TextRange.GetOpenTypeFeature` |
| `set_bullets` | Включает или снимает маркированный список (`enabled`, `paragraph_index`, `symbol`, `font`, `size_pt`, `baseline_shift_pt`, `horizontal_position_mm`, `hanging_indent`) в абзацной рамке. Если `font` не задан, по умолчанию используется текущий шрифт целевого текста (а не фиксированный symbol-шрифт); для явных symbol-шрифтов Windows `installed_fonts()` дополняет `App.FontList` шрифтами `SYMBOL_CHARSET` через `EnumFontFamiliesExW`. Свойство `BulletHangingIndent` назначается явно после `ApplyBulletEffect`. | `TextRange.ApplyBulletEffect` · `TextRange.ApplyNoEffect` · `TextRange.BulletHangingIndent` |
| `set_drop_cap` | Включает или снимает буквицу (`enabled`, `paragraph_index`, `lines_dropped`, `distance_from_text_mm`, `hanging_indent`) для всей истории или одного абзаца абзацной рамки. | `TextRange.ApplyDropCapEffect` · `TextRange.ApplyNoEffect` |

### Геометрия, размеры, соединители и раскладка (0.8.0)

| Инструмент | Параметры и результат | API v26 |
|---|---|---|
| `create_polygon` | Создаёт полигон или звезду (`star`, `sharpness`) с центром `(center_x_mm, center_y_mm)`, радиусом `radius_mm`, числом сторон `sides` (3–500), углом `angle_deg`, опциональным `inner_radius_mm` и стилем заливки/обводки. Проверяет, что фигура в границах страницы. | `Layer.CreatePolygon2` |
| `create_spiral` | Создаёт симметричную (`symmetric`) или логарифмическую (`logarithmic`, с `growth_rate` 1–100) спираль в прямоугольнике `x_mm`/`y_mm`/`width_mm`/`height_mm` с числом витков `revolutions` (1–100) и опциональным стилем. | `Layer.CreateSpiral` |
| `create_grid_boxes` | Создаёт сгруппированную сетку ячеек `columns × rows` в прямоугольнике `x_mm`/`y_mm`/`width_mm`/`height_mm` с проверкой бюджета фигур страницы и опциональным стилем. Возвращает ID группы и `cell_count`. | `Layer.CreateGridBoxes` |
| `create_dimension` | Создаёт редактируемый линейный (`horizontal`, `vertical`, `slanted`) или угловой (`angular`, с вершиной `center`) размер (тип 14) по точкам `point1`/`point2` и опциональной позиции подписи `text_position`. **Ограничение v26.2 COM:** параметры форматирования (`prefix`, `suffix`, `precision`, `show_units`, `boxed_text`) игнорируются CorelDRAW v26.2 COM и берутся из настроек документа по умолчанию. | `Layer.CreateLinearDimension` · `Layer.CreateAngularDimension` · `Document.CreateFreeSnapPoint` |
| `create_connector` | Создаёт соединитель (тип 19) стиля `straight`, `right_angle` (с опциональным `corner_radius_mm`), `bspline` или `bezier` между точками привязки фигур (`shape_id` + `anchor`) и/или свободными точками `point_mm`. | `Layer.CreateConnectorEx` · `Layer.CreateRightAngleConnector` · `SnapPoints.BBox` |
| `repeat_shapes` | Выполняет пошаговое размножение (`copies` 1–500) одной (`shape_id`) или нескольких (`shape_ids`) фигур с шагом `step_x_mm`/`step_y_mm` в режиме `offset` или `spacing` и опцией контроля границ страницы `keep_within_page`. Возвращает `shape_ids` и список созданных объектов. | `Shape.StepAndRepeat` · `ShapeRange.StepAndRepeat` |
| `set_rotation_center` | Устанавливает центр вращения фигуры `(center_x_mm, center_y_mm)` в мм от верхнего левого угла страницы и опционально поворачивает её вокруг этой точки на `angle_deg` против часовой стрелки. | `Shape.SetRotationCenter` · `Shape.RotateEx` |
| `create_angled_guide` | Создаёт непечатную локальную направляющую на активной странице через точку `(x_mm, y_mm)` под углом `angle_deg` против часовой стрелки (на время вызова активирует локальный слой направляющих и восстанавливает активный слой). | `Layer.CreateGuideAngle` |

### Контуры, узлы Безье и подготовка к резке (0.7.0)

| Инструмент | Параметры и результат | API v26 |
|---|---|---|
| `reverse_curve` | Меняет направление обхода всей кривой или одного подконтура (`subpath_index`, с 1). Возвращает число подконтуров и флаги направления `clockwise_before` / `clockwise_after` для замкнутых подконтуров. | `Curve.ReverseDirection` · `SubPath.ReverseDirection` |
| `join_subpaths` | Соединяет соприкасающиеся открытые подконтуры кривой в пределах `tolerance_mm` (по умолчанию `0.0`) с опцией `allow_reversals`. Возвращает число подконтуров, узлов и признак замкнутости до и после операции. | `Curve.JoinTouchingSubpaths` |
| `reduce_nodes_copy` | Создаёт независимую копию кривой со смещением `(0, 0)` и упрощает узлы (`amount` 0–100 или автоподбор `-1.0`). Измеряет `max_deviation_mm`; если задан лимит и отклонение выше, копия удаляется с ошибкой `DEVIATION`. | `Curve.AutoReduceNodes` |
| `remove_overlaps_copy` | Создаёт независимую копию кривой без накладывающихся сегментов, не изменяя оригинал. Возвращает `source_id`, число подконтуров, узлов и длину до и после очистки. | `Curve.RemoveOverlaps` · `Curve.CopyAssign` |
| `insert_curve_node` | Добавляет узел на подконтур (`subpath_index`) или сегмент (`segment_index`, с 1) по смещению `offset` в режиме `relative`, `param` (`0 < offset < 1`) или `absolute` (мм, строго меньше длины цели). Возвращает координаты нового узла и счётчик узлов. | `SubPath.AddNodeAt` · `Segment.AddNodeAt` |
| `set_bezier_handles` | Задаёт управляющие точки кубической кривой Безье (`start_handle`, `end_handle` в мм от верхнего левого угла страницы) и/или типы крайних узлов (`cusp`, `smooth`, `symmetrical`) на выбранном сегменте; линейный сегмент при установке ручек переводится в кривую. | `Segment.SetStartingControlPointPosition` · `Segment.SetEndingControlPointPosition` · `Node.Type` |
| `round_curve_corners` | Применяет `fillet`, `scallop` (`radius_mm`) или `chamfer` (`distance_a_mm`, опционально `distance_b_mm`) ко всей кривой или к списку уникальных индексов `node_indices` (обрабатываются по убыванию, чтобы не смещать индексы). Проверяет фактическое изменение геометрии. | `Shape.Fillet` / `Scallop` / `Chamfer` · `Node.Fillet` / `Scallop` / `Chamfer` |
| `create_boundary_copy` | Создаёт замкнутый внешний контур вокруг одной (`shape_id`) или нескольких (`shape_ids`) фигур со смещением `offset_x_mm`/`offset_y_mm` и опцией `place_on_top`. Исходные фигуры всегда сохраняются (`DeleteSource = False`). | `Shape.CreateBoundary` · `ShapeRange.CreateBoundary` |

Операции с кривыми (кроме `create_boundary_copy`) требуют обычную кривую без PowerClip и присоединённых эффектов; `create_boundary_copy` принимает прямоугольники, эллипсы, кривые, полигоны, текст и группы. Копирующие операции не меняют исходный объект и возвращают `source_id` / `source_ids`.

### Текстовые рамки, интервал и точки градиента

Сопоставление каталога с объектной моделью v26 выявило пробелы в вёрстке текста, оформлении заливок и эффектах. Первыми выбраны операции, от которых зависит повседневная вёрстка буклета или афиши и которые можно независимо проверить после открытия CDR.

| Приоритет и инструмент | Возможность и границы | Официальный API |
|---|---|---|
| 1. `extend_text_frame` | Добавляет на том же слое рамку-продолжение к последней рамке абзацного текста. У всей цепочки одна история. Возвращает ID новой и предыдущей рамок, видимый фрагмент и признак переполнения. До 12 связанных рамок на одной странице. | [TextFrame.LinkTo](https://community.coreldraw.com/sdk/api/draw/26/m/textframe.linkto) |
| 2. `set_text_tracking` | Устанавливает межбуквенный интервал всей однострочной фигурной надписи. Параметр `spacing` в шкале Corel допускает −50…200, значение 0 восстанавливает обычный интервал. Сервис сначала измеряет результат в независимой копии, затем сохраняет верхний левый угол заголовка. | [TextRange.CharSpacing](https://community.coreldraw.com/sdk/api/draw/26/p/textrange.charspacing?lang=vba) |
| 3. `set_gradient_stops` | Заменяет промежуточные точки существующей линейной или радиальной заливки. Принимает до 16 позиций от 1 до 99% по возрастанию с цветами RGB или CMYK. Пустой список оставляет только два крайних цвета. | [FountainColors.Add](https://community.coreldraw.com/sdk/api/draw/26/m/fountaincolors.add) |

При экспорте проверенного заголовка FOLIO штатный фильтр SVG v26.2 опустил межбуквенный интервал. CorelX измеряет добавочное расстояние в копии документа и сохраняет его в атрибуте `dx` живого SVG-текста. Это поддержано для однозначно распознаваемой однострочной надписи без преобразований, с простыми латинскими, греческими или кириллическими буквами. Для сложного набора доступен экспорт текста в кривые. Одинаковые заголовки можно экспортировать по одному объекту. [SVGExport v26](https://community.coreldraw.com/sdk/api/draw/26/c/svgexport?lang=vb)

### Колонки, плоская тень и четырёхугольная оболочка

| Инструмент | Параметры и результат | API v26 |
|---|---|---|
| `set_frame_columns` | Делит одну самостоятельную абзацную рамку на 1–8 равных колонок. Задайте число колонок и межколонник в мм. Возвращает измеренные ширины, интервалы и признак переполнения. Одна колонка с нулевым интервалом восстанавливает набор на всю ширину. | [TextFrame.SetColumns](https://community.coreldraw.com/sdk/api/draw/26/m/textframe.setcolumns) |
| `set_drop_shadow` | Для прямоугольника, эллипса, кривой или фигурного текста создаёт либо меняет одну плоскую тень. Смещение задаётся в мм, положительный Y направлен вниз. Непрозрачность и растушёвка принимают 0–100, цвет — RGB или CMYK. До записи сервис проверяет габариты тени в отдельной копии. Для повторной настройки передайте ID исходной фигуры. | [Shape.CreateDropShadow](https://community.coreldraw.com/sdk/api/draw/26/m/shape.createdropshadow) · [EffectDropShadow](https://community.coreldraw.com/sdk/api/draw/26/c/effectdropshadow) |
| `set_envelope` | Создаёт или меняет одну оболочку у тех же типов объектов. Задайте четыре вершины выпуклого четырёхугольника в мм от верхнего левого угла страницы по часовой стрелке, начиная с верхней левой. Используется режим putty с сохранением прямых линий. Возвращает фактические узлы оболочки. | [Shape.CreateEnvelopeFromCurve](https://community.coreldraw.com/sdk/api/draw/26/c/shape?lang=js) |

Тень и оболочка адресуются через исходную фигуру. Для повторной настройки применяется существующий эффект. Операции отклоняют сочетание нескольких эффектов на одном объекте и работу с содержимым PowerClip. `inspect_owned_shape` считывает параметры эффектов и геометрию колонок. Рабочий CDR сохраняет их редактируемость. Опубликованные PDF, SVG и PNG проверены по отображению. [Журнал PRISM](docs/verification.md)

### Расширенная обработка векторных и текстовых объектов

| Операция | Область применения и результат | API v26 |
|---|---|---|
| `convert_to_curves_copy` | Из прямоугольника, эллипса или однострочного фигурного текста создаёт самостоятельную кривую в заданной точке страницы. Возвращает ID исходника, ID копии и число узлов. Исходный текст остаётся редактируемым. | [Shape.ConvertToCurves](https://community.coreldraw.com/sdk/api/draw/26/m/shape.converttocurves?lang=cpp) |
| `mirror_shape` | Отражает объект на редактируемом слое в его текущих габаритах. Доступны горизонтальная, вертикальная оси и обе сразу. Для зеркальной пары сначала дублируют объект. | [Shape.Flip](https://community.coreldraw.com/sdk/api/draw/26/m/shape.flip?lang=js) |
| `set_rectangle_corners` | Применяет к четырём углам нативного прямоугольника общий радиус в мм и стиль — округлый, вогнутый либо фаску. Проверяет максимальный радиус на объекте и возвращает четыре измерения. | [Rectangle](https://community.coreldraw.com/sdk/api/draw/26/c/rectangle?lang=cpp) · [cdrCornerType](https://community.coreldraw.com/sdk/api/draw/26/e/cdrcornertype?lang=cs) |

### Карточки с текстовыми акцентами, SVG и направляющими

| Инструмент | Параметры и область действия | API v26 |
|---|---|---|
| `format_word` | В фигурном или абзацном тексте находит целое слово с учётом регистра. `occurrence` нумеруется с 1. Можно отдельно менять `bold`, `italic`, `size_pt` и сплошной RGB/CMYK `color`. Сервис проверяет текст выбранного диапазона перед записью и считывает оформление после неё. | [Text.Range](https://community.coreldraw.com/sdk/api/draw/26/m/text.range) |
| `export_svg` | По умолчанию экспортирует текущую страницу, а с `shape_id` — отдельный объект верхнего уровня по его геометрическим габаритам. Положительные ширина и высота обязательны. `text_as_curves` по умолчанию выключен. Для живого текста используется шрифт системы просмотра. CorelX встраивает изображения, отключает JavaScript, удаляет стандартную внешнюю декларацию DTD и сверяет физический размер SVG до публикации. | [Document.ExportEx](https://community.coreldraw.com/sdk/api/draw/26/m/document.exportex?lang=js) |
| `create_guide` | Создаёт нативную непечатную направляющую на локальном слое активной страницы. Положение вертикальной задаётся от левого края, горизонтальной — от верхнего, в мм. Возвращает измеренную координату и ID. Дерево документа показывает ориентацию и положение. | [Layer.CreateGuide](https://community.coreldraw.com/sdk/api/draw/26/m/layer.createguide) |

### Обводка, подконтуры и локальные символы

| Инструмент | Что изменяет в собственном тестовом документе | API v26 |
|---|---|---|
| `outline_to_object_copy` | Берёт обводку прямоугольника, эллипса или кривой и ставит её залитую векторную копию в заданные координаты. Для окружности результат сохраняет отверстие. У оригинала остаются заливка и перо. | [Outline.ConvertToObject](https://community.coreldraw.com/sdk/api/draw/26/m/ivgoutline.converttoobject) |
| `break_apart_curve_copy` | Разделяет копию составной кривой и возвращает ID и габариты самостоятельной фигуры для каждого подконтура. Первоначально части находятся на месте оригинала, их можно независимо перемещать и окрашивать. | [Shape.BreakApartEx](https://community.coreldraw.com/sdk/api/draw/26/m/shape.breakapartex?lang=cpp) |
| `define_symbol` | Превращает исходную векторную фигуру или группу в первый экземпляр нового именованного определения. Возвращает новый ID экземпляра. | [Shape.ConvertToSymbol](https://community.coreldraw.com/sdk/api/draw/26/m/shape.converttosymbol) |
| `place_symbol` | По имени определения создаёт экземпляр на текущей странице в заданных координатах и габаритах. Использует библиотеку именно этого документа. | [Layer.CreateSymbol](https://community.coreldraw.com/sdk/api/draw/26/m/layer.createsymbol) |
| `set_symbol_fill` | Меняет сплошную RGB/CMYK-заливку всех векторных компонентов именованного определения, включая компоненты в группе. Все его экземпляры обновляются. Дерево и инспектор показывают имя и число экземпляров. | [SymbolDefinition](https://community.coreldraw.com/sdk/api/draw/26/c/symboldefinition) |

Операции рассчитаны на обычные прямоугольники, эллипсы и кривые без PowerClip и присоединённых эффектов. Для символа можно использовать и группу из таких объектов. Имена определений уникальны в документе, размещение и редактирование ограничены локальными определениями. Сохранённый через сервис CDR можно снова открыть рабочей копией по его `template_asset` в той же сессии. Для произвольного предоставленного оператором CDR прежняя проверка допустимых типов по-прежнему исключает объекты-символы.

### Наклон, интерактивный переход и наложение красок

| Инструмент | Параметры и результат | API v26 |
|---|---|---|
| `skew_shape` | Добавляет наклон от −75° до +75° по одной оси. Верхний левый угол габаритов сохраняется. Сервис заранее проверяет, помещается ли наклонённый габаритный прямоугольник на странице. | [Shape.Skew](https://community.coreldraw.com/sdk/api/draw/26/m/shape.skew) |
| `create_blend` | Создаёт прямой редактируемый переход между `shape_id` и `target_id` на одном слое. Возвращает ID группы, число шагов и фактические `start_id` и `end_id`. Порядок концов назначает Corel; после переноса фигур на другой слой он может отличаться от порядка аргументов. | [Shape.CreateBlend](https://community.coreldraw.com/sdk/api/draw/26/m/shape.createblend) |
| `set_blend_steps` | Меняет число промежуточных фигур по ID группы. Дерево страницы показывает оба конца и текущие шаги. Допустимо 1–64 шага в переходе и до 256 на странице. | [EffectBlend.BlendGroup](https://community.coreldraw.com/sdk/api/draw/26/p/effectblend.blendgroup) |
| `set_overprint` | Для вектора или текста отдельно задаёт `fill` и `outline`. Значение `true` включает наложение, `false` задаёт выворотку. Пропущенный канал сохраняет состояние. Для включения требуется существующая заливка или обводка. `inspect_owned_shape` считывает оба флага. | [Shape.OverprintFill и OverprintOutline](https://community.coreldraw.com/sdk/api/draw/26/c/shape?lang=js) |

Наклон и создание перехода работают с отдельными прямоугольниками, эллипсами и кривыми без PowerClip и присоединённых эффектов. В `publish_pdf` и `publish_series` параметр профиля `preserve_overprints` позволяет явно сохранить или отключить наложения при публикации. Цветоделение проверено на процессных C, M и Y в PDF/X-4. Параметры производственного заказа и требования к плашечным краскам задаёт типография.

### Базовые операции

| Задача | Операции MCP | Что получает агент |
|---|---|---|
| Проверить соединение, прочитать структуру | `health`, `list_documents`, `inspect_document`, `list_shapes` | Версия, документы, страницы, слои, типы и координаты объектов |
| Создать заготовку и геометрию | `create_document`, `create_rectangle`, `create_ellipse`, `create_path` | Начальный тестовый лист, прямоугольники, окружности, эллипсы, ломаные и кубические кривые. У пути один открытый или замкнутый подконтур и до 128 заданных сегментов |
| Разместить элементы | `move_shape`, `resize_shape`, `rotate_shape`, `duplicate_shape`, `order_shape` | Абсолютные координаты, размеры, угол, независимая копия, передний или задний план слоя |
| Оформить объекты | `set_fill`, `set_outline` | Сплошной RGB или CMYK, удаление заливки или обводки, толщина обводки |
| Работать с фигурным текстом | `create_text`, `edit_text` | Однострочная надпись, замена текста и установка кегля с сохранением верхнего левого угла |
| Проверить объект | `inspect_owned_shape` | Фактические границы, угол, слой, порядок, цвет. Для текста также строка и кегль, для кривой число узлов и замкнутость |
| Выпустить файлы | `save_as`, `export_preview`, `export_pdf` | Новый CDR с повторным открытием, PNG в заданном DPI, одностраничный пробный PDF |

Геометрия строится вызовами VGCore. Для кривой агент задаёт конечную точку каждого сегмента и, при необходимости, обе управляющие точки. Цвета RGB передаются тремя целыми числами от 0 до 255, CMYK — четырьмя от 0 до 100. Геометрические границы объекта измеряются без толщины обводки. [Создание эллипса](https://community.coreldraw.com/sdk/api/draw/26/m/layer.createellipse) · [Подконтур](https://community.coreldraw.com/sdk/api/draw/26/m/curve.createsubpath) · [Сегмент Безье](https://community.coreldraw.com/sdk/api/draw/26/m/subpath.appendcurvesegment2) · [Копия](https://community.coreldraw.com/sdk/api/draw/26/m/shape.duplicate) · [Заливка](https://community.coreldraw.com/sdk/api/draw/26/m/fill.applyuniformfill)

## Шесть направлений универсального адаптера

| Направление | Возможности для агента | Приёмочная задача и опора в API v26 |
|---|---|---|
| 1. Компоновка | Именованные слои, перенос на слой, группировка и разгруппировка по явным ID, выравнивание и равные интервалы. Дать агенту чтение дерева и привязку к странице или опорному объекту | Из трёх разнородных элементов собрать карточку, перенести группу на слой, проверить состав, интервалы и порядок после повторного открытия. [MoveToLayer](https://community.coreldraw.com/sdk/api/draw/26/m/shape.movetolayer) · [Group](https://community.coreldraw.com/sdk/api/draw/26/m/shaperange.group) · [AlignAndDistribute](https://community.coreldraw.com/sdk/api/draw/26/m/shaperange.alignanddistribute?lang=vb) |
| 2. Работа с материалами | Реестр явно разрешённых входных файлов, импорт локальных изображений и векторов, открытие рабочей копии шаблона, подстановка по имени, кадрирование в PowerClip | Собрать карточку из тестового шаблона и двух независимых ресурсов. Проверить вложенность, геометрию, отсутствие внешних ссылок и сохранность исходников. [ImportEx](https://community.coreldraw.com/sdk/api/draw/26/m/layer.importex) · [AddToPowerClip](https://community.coreldraw.com/sdk/api/draw/26/m/shape.addtopowerclip?lang=vb) |
| 3. Типографика и страницы | Выбор установленного шрифта и начертания, абзацный текст в рамке, выравнивание строк, контроль переполнения, явный адрес страницы, многостраничный PDF | Сверстать двухстраничную листовку, проверить рамки, шрифты, текст и порядок страниц при экспорте. [CreateParagraphText](https://community.coreldraw.com/sdk/api/draw/26/m/layer.createparagraphtext) · [TextRange.Font](https://community.coreldraw.com/sdk/api/draw/26/p/textrange.font) · [AddPages](https://community.coreldraw.com/sdk/api/draw/26/m/ivgdocument.addpages) |
| 4. Векторное конструирование | Чтение и редактирование узлов, составные контуры, объединение, вычитание, пересечение, контуры с отступом. Сначала выполнять операции на копиях фигур | Собрать знак с отверстием, проверить замкнутость, число подконтуров и сохранность обеих исходных фигур. [Node.SetPosition](https://community.coreldraw.com/sdk/api/draw/26/m/ivgnode.setposition) · [Weld](https://community.coreldraw.com/sdk/api/draw/26/m/shape.weld) · [Trim](https://community.coreldraw.com/sdk/api/draw/26/m/shape.trim) · [Intersect](https://community.coreldraw.com/sdk/api/draw/26/m/shape.intersect) |
| 5. Оформление и растр | Градиенты, прозрачность, эффекты, дополнительные стили пера, управление растровым превью и разрешением. Поддержку каждого фильтра проверять на установленной версии | Сравнить повторно открытый CDR и растр с контрольным макетом. Проверить видимые цвета и геометрию после применения эффекта. [ApplyFountainFill](https://community.coreldraw.com/sdk/api/draw/26/m/fill.applyfountainfill) · [CreateContour](https://community.coreldraw.com/sdk/api/draw/26/m/shape.createcontour?lang=cpp) · [ExportBitmap](https://community.coreldraw.com/sdk/api/draw/26/m/document.exportbitmap) |
| 6. Предпечатная подготовка и серийный выпуск | Отчёт по шрифтам, разрешению и цвету, производственные параметры PDF, пакет вариантов по таблице, протокол результатов по каждому экземпляру | Выпустить серию по согласованному профилю, проверить PDF отдельным читателем. Параметры цветоделения, выпуска за обрез и пресета задаёт производство. Отправка на физический принтер требует отдельного подтверждения. [PublishToPDF](https://community.coreldraw.com/sdk/api/draw/26/m/document.publishtopdf) · [PrintSettings](https://community.coreldraw.com/sdk/api/draw/26/p/document.printsettings?lang=vba) |

### Новые инструменты

| Задача | Операции |
|---|---|
| Компоновка | `document_tree`, `create_layer`, `move_to_layer`, `group_shapes`, `ungroup_shapes`, `arrange_shapes` |
| Материалы и шаблоны | `list_assets`, `import_asset`, `open_template_copy`, `name_shape`, `replace_fields`, `powerclip` |
| Типографика и страницы | `list_fonts`, `create_paragraph`, `format_text`, `add_page`, `activate_page` |
| Конструирование | `inspect_nodes`, `move_node`, `boolean_shapes`, `offset_contour` |
| Оформление и растр | `gradient_fill`, `set_transparency`, `set_pen_style`, `rasterize_copy`, `bitmap_effect_copy` |
| Выпуск | `preflight_document`, `publish_pdf`, `publish_series` |

`document_tree` возвращает страницы, локальные слои, ID объектов и их родителей, включая группы и содержимое PowerClip. Размещение и выравнивание адресуют объекты верхнего уровня текущей страницы. `activate_page` явно меняет её. Лимиты сеанса — 12 собственных документов, 12 страниц в документе, до 5 000 объектов на странице с учётом вложенности для пакетных операций и 32 слоя на странице. Узлы нумеруются с единицы. В `trim` первый объект служит резаком для второго. Булевы операции сохраняют исходные фигуры. Растеризация и растровый эффект возвращают новую копию.

### Локальные материалы

Пример поручения агенту после подключения сервера с записью: «Создай рабочую копию шаблона `card`. Замени текст поля `Title` на “Весенний выпуск”, помести материал `photo` в рамку `PhotoFrame`, затем покажи состав страниц и отчёт по шрифтам и разрешению. Сохрани отдельный CDR». Имена шаблона и материалов берутся из реестра оператора, имена полей и рамок — из дерева конкретного шаблона.

Оператор указывает путь к JSON-реестру в окружении **процесса сервера**. Ключ служит именем материала, значение — абсолютным локальным путём или путём относительно реестра. Скопируйте [пример реестра](examples/assets.example.json) в `examples/assets.json` и укажите в нём существующий локальный файл, разрешённый для импорта.

~~~powershell
$env:CORELX_ASSET_MANIFEST=(Resolve-Path examples/assets.json).Path
~~~

После запуска CLI, MCP или REST с этим окружением `list_assets` покажет доступные ID. Для MCP можно задать переменную в секции `env` локальной конфигурации сервера. PNG декодируется в память. В SVG поддерживаются группы и базовые геометрические элементы с числовыми параметрами и сплошным цветом. Ссылки, скрипты, стили CSS и внешние ресурсы отклоняются. Байты изображений фиксируются при старте. Каталог путей через инструменты агента менять нельзя.

Для шаблона, сохранённого через `save_as`, используйте возвращённый `template_asset` в том же сеансе. Для своего CDR добавьте точный файл в реестр или передайте `--cdr-file`. Сервис проверяет страницы, типы объектов и внешние растровые ссылки. Поддерживаемые объекты исходного шаблона — прямоугольники, эллипсы, кривые, многоугольники, встроенные растры, текст и группы. Для типа 0 допустимы только безымянные записи размером до 0,001 мм по каждой оси без заливки, обводки, эффектов или вложенного содержимого. При отказе сервис указывает страницу, ID и тип объекта.

## Пакетное создание векторных объектов

`create_shapes_batch` создаёт набор нативных векторных объектов за один вызов на собственном документе (`doc_id`, `revision`). Передайте ровно один источник: `shapes` — массив элементов `rect`, `ellipse`, `path`, либо `asset` — ID разрешённого локального UTF-8 JSON-массива в `CORELX_ASSET_MANIFEST`. Координаты и размеры в миллиметрах, элементы `path` содержат начальную точку, прямые или кубические сегменты и `closed`. Допустимы RGB/CMYK, `fill`, `outline` с толщиной в мм, `name`; для прямоугольника — `radius_mm`.

Пример аргументов (замените `doc_id` и `revision` значениями ответа `create_document`):

```json
{
  "doc_id": "00000000000000000000000000000000",
  "revision": 0,
  "shapes": [
    {"type":"rect","x_mm":5,"y_mm":5,"width_mm":15,"height_mm":10,"fill":{"color":{"r":30,"g":100,"b":220}},"outline":null},
    {"type":"ellipse","x_mm":25,"y_mm":5,"width_mm":12,"height_mm":10,"fill":null,"outline":{"color":{"r":30,"g":40,"b":50},"width_mm":0.2}}
  ],
  "return_ids": true
}
```

Необязательные `label` (имя группы Undo), `layer_name` (существующий целевой слой) и `return_ids` (ID объектов во входном порядке). Ответ содержит `created_count`, `error_count`, `errors`, слой, новую ревизию и `shape_ids`, если они запрошены. Вся геометрия проверяется до импорта. Лимит — до 5000 объектов верхнего уровня на странице с учётом уже существующих, до 10 МиБ JSON; остальные ограничения документа сохраняются. Допустимы и старые элементы с `kind`, но новые примеры используют каноническое поле `type`. Успешный пакет удаляется одним Undo, исходные объекты сохраняются. При неполном сбое сервис проверяет состояние рабочей копии; не повторяйте неизвестный результат автоматически.

Схема и проверяемый CLI-сценарий:

```powershell
.\.venv\Scripts\python.exe -m corelx create_shapes_batch --schema
.\.venv\Scripts\python.exe -m corelx --activate --allow-test-write --discard-tests batch --input examples/bulk-contours.json
```

Отдельный нагрузочный сценарий [scripts/check_shapes_batch.py](scripts/check_shapes_batch.py) проверяет 1695 контуров, сохранение, повторное открытие и Undo. См. [измерения](docs/verification.md#verified-save-performance-040). В отличие от CLI `batch`, который выполняет последовательность отдельных операций, `create_shapes_batch` создаёт много объектов одной операцией.

## Готовые CDR, сортировка и спуск по сетке

Эта команда разрешает один доверенный файл в MCP stdio под Windows.

```powershell
.\.venv\Scripts\python.exe -m corelx.mcp_server --activate --allow-test-write --cdr-file "D:\Jobs\design.cdr"
```

Этот аргумент можно добавить в локальную конфигурацию клиента. `list_assets` покажет ID `local-cdr`. Для `open_template_copy` передайте `{"asset":"local-cdr"}`. Современный CDR в формате ZIP-пакета можно открывать сразу с диска. Сервис проверяет структуру пакета, отклоняет записи VBA и скриптов и передаёт Corel отдельную копию файла. Для старого RIFF можно сначала открыть сохранённый файл в CorelDRAW или явно разрешить один доверенный файл флагами `--cdr-file` и `--allow-legacy-cdr`. В этом режиме проверяются заголовок и длина RIFF, а также известные признаки VBA. Пользуйтесь им только для проверенных файлов. Если одобренный оригинал уже открыт и содержит несохранённые изменения, сохраните его вручную перед клонированием. В обоих случаях возвращаются новый `doc_id` и ревизия `0`. Разрешайте только доверенные CDR. Проверка структуры пакета рассчитана на допуск файла к обработке и не заменяет проверку его содержимого.

Если указанные в метаданных CDR шрифты отсутствуют в списке CorelDRAW, сервер возвращает `TEMPLATE_FONTS` с именами до открытия файла. Для пробы с временной подстановкой используйте `--allow-font-substitution`. В ответе будут `missing_fonts` и `font_substitution`. CorelX восстанавливает прежний режим PANOSE после открытия. Сверьте текст на копии перед печатью. Для RIFF без списка шрифтов и макетов с неполной метаинформацией возможны диалоги CorelDRAW.

В служебных копиях и выходном CDR включено встраивание ICC. При повторном открытии CorelX сравнивает RGB и CMYK с исходным документом. Если число верхних объектов или результат рекурсивного поиска на любой странице превышает 100, сервис использует `SaveAsCopy` для собственной несохранённой копии. CorelDRAW может по-разному сериализовать одну страницу. При регистрации и после успешных операций сервис получает шесть контрольных снимков и принимает только точное совпадение всех хешей раздела `content/` с одним из них. После открытия проверяются размеры страниц и счётчики фигур. В ответе больших документов `shapes` обозначает верхний уровень, а `recursive_count` — результат рекурсивного поиска CorelDRAW. Для проверки вложенных и скрытых объектов используйте `document_tree`, поскольку поиск может вернуть меньше фигур.

Если рекурсивный поиск возвращает меньше фигур, чем прямой подсчёт на странице, CorelX переходит на полный обход дерева независимо от размера документа. В этом режиме проверяются слои, имена, типы, вложенность и геометрия всех объектов. При повторном открытии сравнивается соответствие родителей новым ID. На больших листах эта проверка занимает больше времени.

Для новых листов, созданных через `create_document`, сервис получает контрольный снимок через `Clone`. В CorelDRAW 26.2 вызов `SaveAsCopy` на таком листе может привязать к нему путь временного файла. Для больших копий из существующих CDR и листов спуска с полным результатом рекурсивного поиска применяется `SaveAsCopy`.

Для длительных операций сохранения, спуска, проверки, экспорта и сортировки лимит ожидания очереди составляет 60 с. Если COM уже начал работу, сервер ждёт фактического результата и пишет в журнал `WAITING_FOR_COM`. Тайм-аут самого MCP-клиента задаётся отдельно. При повторе запроса с прежней ревизией сервис возвращает `STALE`, а при занятом имени в текущей ревизии — `EXISTS`.

- `sort_named_groups` принимает `doc_id`, `revision`, `x_mm`, `y_mm`, `columns` и необязательные `gap_x_mm`, `gap_y_mm`, `layer_name`, `order` и `return_order`. Сортируются именованные группы верхнего уровня текущего слоя или указанного слоя. С `return_order: true` ответ содержит имена, ID и координаты до и после. Для вложенных групп сначала раскройте внешнюю через `ungroup_shapes` на рабочей копии и задайте подписи через `name_shape`. Порядок без учёта регистра, Ё следует после Е, одинаковые ключи сохраняют исходный порядок. Группы перемещаются без масштабирования, слева направо по строкам. Операция проверяет, что вся раскладка помещается на странице, и увеличивает ревизию один раз. Существующие объекты вне сортировки остаются на своих местах, их пересечения с новой раскладкой проверяются отдельно.
- `impose_grid` принимает `doc_id`, `revision`, `width_mm`, `height_mm`, `rows`, `columns`, поля `margin_x_mm` и `margin_y_mm`, зазоры `gap_x_mm` и `gap_y_mm` и массив `slots`. Для сетки 2×2 подойдёт `[{"page":2},{"page":1,"rotation_deg":90},null,{"page":3}]`. Нумерация страниц с единицы, слоты заполняются слева направо по строкам, затем на следующем листе. Поворот против часовой стрелки кратен 90°. В ячейке центрируется формат исходной страницы в масштабе 100%. Выход — отдельный редактируемый документ и список раскладок с координатами. Объекты каждого печатного листа размещаются на одном слое. Исходный документ сохраняет ревизию. Для файлов вызовите `save_as` и `publish_pdf` с выходным `doc_id`.

По умолчанию спуск рассчитан на одиночные страницы с видимыми печатными объектами внутри формата. С 0.5.0 параметр `bleed_mm` (0–25 мм) резервирует симметричный вылет без масштабирования, а `allow_powerclips:true` разрешает поддерживаемые PowerClip с заблокированным содержимым. Печатный фон, печатные мастер-объекты, связанные текстовые рамки, неподдерживаемые PowerClip и присоединённые эффекты отклоняются. При отказе из-за объекта ответ указывает страницу, ID и причину. Если рисунок выходит за формат, `BOUNDS` содержит его габариты, координаты и размер страницы. Спуск тетрадей, дуплекс, индивидуальные несимметричные вылеты и компенсация смещения при фальцовке выходят за рамки сетки. Параметры выпуска PDF по-прежнему задаёт оператор.

### Растровые эффекты

Для растрового эффекта сервис временно выделяет объект по его проверенному ID в собственном документе, выводит его видимый RGB-растр с альфа-каналом в локальную служебную папку, меняет пиксели через Pillow и встраивает копию через CorelDRAW. После операции восстанавливается исходное выделение. Исходный растр остаётся самостоятельным объектом. Масштаб, режим и DPI новой растровой копии также можно задавать отдельно через `rasterize_copy`.

### Проверка перед выпуском и серия

`preflight_document` принимает минимальный DPI и возвращает шрифты, профили документа, цветовые модели, разрешения растров и проблемы с переполнением текста. Для градиентов проверяются конечные цвета. Поля PDF по обрезному и дообрезному формату проверяются после записи по каждой странице. При выборе PDF/X проверяется маркер стандарта и наличие OutputIntent. Параметр `output_condition` требует точного идентификатора из PDF, `output_icc_profile` — точного описания встроенного ICC-профиля. Параметры производства задаёт оператор. Значения из примера предназначены для воспроизведения теста.

`publish_series` принимает массив строк с уникальными именами файлов и словарями замен. Для каждой строки создаётся отдельная рабочая копия. Поле `complete` показывает результат всей серии. В `rows` успешная строка содержит путь к PDF, при отказе проверки возвращаются код и пояснение. Уже опубликованные файлы сохраняются. Для новой попытки в том же каталоге передавайте только оставшиеся строки.

В общем профиле серии `output_icc_profile` задаёт ожидаемое описание встроенного ICC. Укажите `output_condition`, только если производство задало точное значение PDF-поля `OutputConditionIdentifier`. Если нужны оба, проверка требует их совпадения в одном OutputIntent. У проверенных билетов ORBIT идентификатор равен `Custom`, а описание встроенного профиля — `ISO Coated v2 (ECI)`.

~~~powershell
.\.venv\Scripts\python.exe -m corelx --activate --allow-test-write --discard-tests batch --input examples/brochure.json
~~~

## Запуск тестового сценария

Следующая команда создаёт два эллипса с разными цветовыми моделями и сохраняет новый CDR. В CLI-сценарии `shape_id: "@last"` ссылается на объект из ответа непосредственно предыдущего шага и требует `doc_id: "@last"`. В пакете CLI сразу после `save_as` можно передать `asset: "@last"` в `open_template_copy`. В MCP агент передаёт реальные ID из ответов.

~~~powershell
.\.venv\Scripts\python.exe -m corelx --activate --allow-test-write --discard-tests batch --input examples/vector-batch.json
~~~

Точечная проверка каждого инструмента через реальный MCP stdio в интерактивном Windows-сеансе:

~~~powershell
.\.venv\Scripts\python.exe scripts/mcp_check.py
~~~

Редактирование и подробное чтение текста доступны только для документов, созданных текущим процессом CorelX. Операции с вложенностью адресуют родителя или именованное текстовое поле; дерево хранит связь с дочерними объектами. После внешнего изменения или ошибки посреди записи сервис блокирует следующие изменения этого документа. Результаты остаются локальными. [Политика и подключения](README.md) · [Результаты испытаний](docs/verification.md)

Результаты финальной проверки версии 0.4.0, включая ускорение сохранения, ограничения PowerClip и временной подстановки шрифтов: [Verification](docs/verification.md#verified-save-performance-040).
