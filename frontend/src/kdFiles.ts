/** Что бывает КД: чертежи и модели САПР, картинки, документы, архивы. Тот же список держит сервер (`project_kitset.DOCUMENT_EXTENSIONS`),
 *  равенство проверяет тест; отказывает сервер — здесь только подсказка окну выбора файла. */
export const KD_EXTENSIONS = (
  "pdf dwg dxf dwt dwf dwfx dgn cdw cdt frw spw kdw m3d a3d t3d sldprt sldasm slddrw ipt iam idw ipn prt asm drw " +
  "par psm catpart catproduct catdrawing step stp iges igs stl obj 3mf 3dm x_t x_b sat jt vsd vsdx sch schdoc pcb " +
  "pcbdoc brd kicad_sch kicad_pcb gbr ger drl png jpg jpeg jfif gif bmp tif tiff webp heic heif svg eps ai cdr psd " +
  "djvu djv doc docx docm rtf odt txt md csv tsv xls xlsx xlsm xlsb ods ppt pptx odp xps oxps xml json html htm eml " +
  "msg zip rar 7z tar gz tgz"
).split(" ");

export const KD_ACCEPT = KD_EXTENSIONS.map((extension) => `.${extension}`).join(",");
