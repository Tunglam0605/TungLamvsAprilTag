"""Generate standard Microsoft Word documentation for handover package.

Follows docs/WORD_DOCUMENT_STANDARD.md:
- Times New Roman font throughout
- Normal body text: 12pt, 1.5 line spacing
- Word heading styles (Heading 1, Heading 2, Heading 3)
- Real automatic Table of Contents field
- Automatic page numbers in footer
- Formatted tables with left margin alignment and centered headers.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from docx import Document
from docx.enum.table import WD_CELL_VERTICAL_ALIGNMENT, WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor


def add_page_number_to_footer(footer) -> None:
    p = footer.paragraphs[0]
    p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
    run = p.add_run("Trang ")
    run.font.name = "Times New Roman"
    run.font.size = Pt(10)

    # Page field
    fld1 = OxmlElement("w:fldSimple")
    fld1.set(qn("w:instr"), "PAGE")
    p._p.append(fld1)

    run2 = p.add_run(" / ")
    run2.font.name = "Times New Roman"
    run2.font.size = Pt(10)

    # Numpages field
    fld2 = OxmlElement("w:fldSimple")
    fld2.set(qn("w:instr"), "NUMPAGES")
    p._p.append(fld2)


def add_toc_field(p) -> None:
    p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    run = p.add_run()
    fld_char_begin = OxmlElement("w:fldChar")
    fld_char_begin.set(qn("w:fldCharType"), "begin")
    instr_text = OxmlElement("w:instrText")
    instr_text.set(qn("xml:space"), "preserve")
    instr_text.text = 'TOC \\o "1-3" \\h \\z \\u'
    fld_char_separate = OxmlElement("w:fldChar")
    fld_char_separate.set(qn("w:fldCharType"), "separate")
    fld_char_end = OxmlElement("w:fldChar")
    fld_char_end.set(qn("w:fldCharType"), "end")

    run._r.append(fld_char_begin)
    run._r.append(instr_text)
    run._r.append(fld_char_separate)
    run._r.append(fld_char_end)


def format_table(table, col_widths=None) -> None:
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    for row_idx, row in enumerate(table.rows):
        is_header = row_idx == 0
        for col_idx, cell in enumerate(row.cells):
            cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
            if col_widths and col_idx < len(col_widths):
                cell.width = Inches(col_widths[col_idx])
            for p in cell.paragraphs:
                p.paragraph_format.line_spacing = 1.15
                p.paragraph_format.space_before = Pt(3)
                p.paragraph_format.space_after = Pt(3)
                if is_header:
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    for r in p.runs:
                        r.font.name = "Times New Roman"
                        r.font.size = Pt(11)
                        r.font.bold = True
                else:
                    if col_idx == 0:  # STT or Index
                        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                    for r in p.runs:
                        r.font.name = "Times New Roman"
                        r.font.size = Pt(11)


def build_handover_doc(output_path: Path) -> None:
    doc = Document()

    # Base styling
    normal_style = doc.styles["Normal"]
    normal_style.font.name = "Times New Roman"
    normal_style.font.size = Pt(12)
    normal_style.font.color.rgb = RGBColor(0, 0, 0)

    # Page setup
    for s in doc.sections:
        s.top_margin = Inches(1.0)
        s.bottom_margin = Inches(1.0)
        s.left_margin = Inches(1.0)
        s.right_margin = Inches(1.0)
        add_page_number_to_footer(s.footer)

    # Title
    p_title = doc.add_paragraph()
    p_title.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_org = p_title.add_run("TÀI LIỆU LƯU HÀNH NỘI BỘ\n")
    r_org.font.name = "Times New Roman"
    r_org.font.size = Pt(13)
    r_org.font.bold = True

    r_title = p_title.add_run(
        "HƯỚNG DẪN TRIỂN KHAI VÀ VẬN HÀNH HỆ THỐNG\nVISION APRILTAG"
    )
    r_title.font.name = "Times New Roman"
    r_title.font.size = Pt(18)
    r_title.font.bold = True

    p_meta = doc.add_paragraph()
    p_meta.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r_meta = p_meta.add_run(
        "Hệ thống: Warehouse Vision AprilTag | Phiên bản: v0.9.0 | Ngày: 26/08/2026"
    )
    r_meta.font.name = "Times New Roman"
    r_meta.font.size = Pt(12)
    r_meta.font.italic = True

    doc.add_paragraph()

    # Table of Contents
    h_toc = doc.add_heading("MỤC LỤC", level=1)
    h_toc.paragraph_format.space_before = Pt(12)
    p_toc = doc.add_paragraph()
    add_toc_field(p_toc)
    doc.add_page_break()

    # Section 1
    doc.add_heading("1. Giới thiệu tổng quan hệ thống Vision AprilTag", level=1)
    p = doc.add_paragraph(
        "Hệ thống Vision AprilTag là giải pháp phần mềm thị giác máy tính công nghiệp phục vụ việc"
        " tự động giám sát, nhận diện vị trí và trạng thái ô kệ kho hàng theo thời gian thực"
        " (Warehouse Slot Occupancy & Relocation Tracking). Hệ thống đáp ứng các tiêu chuẩn"
        " khắt khe về độ trễ, độ bền công nghiệp và an toàn vận hành trong nhà máy và kho."
    )
    p.paragraph_format.line_spacing = 1.5

    p_feat = doc.add_paragraph("Các tính năng cốt lõi:")
    p_feat.paragraph_format.line_spacing = 1.5
    features = [
        "Xử lý đa luồng camera RTSP đồng thời với tăng tốc phần cứng VAAPI (GPU Decoding).",
        "Lõi kép C++ Native AprilTag Detector kết hợp Partial Bit Matching cho độ trễ chỉ 0.01 ms.",
        (
            "Bộ lọc chống nhiễu hai chiều 2.0s: Đảm bảo chuyển trạng thái EMPTY và OCCUPIED"
            " ổn định tuyệt đối, tự động hủy khi mất dấu giữa chừng."
        ),
        (
            "Chụp ảnh bằng chứng lịch sử đồng bộ (Evidence Capture) với chuỗi dự phòng đa"
            " camera (Multi-Camera Fallback) đảm bảo 100% không sót ảnh."
        ),
        "Phân quyền bảo mật RBAC phân định rõ quyền Vận hành (Operator) và Quản trị (Admin).",
        "Giao diện WebUI Realtime với Server-Sent Events (SSE) và Fast JPEG streaming.",
        "Xuất bản dữ liệu kép (JSON + Binary Bitmask) về máy chủ WCS/FMS qua giao thức MQTT.",
        "Kiểm định độ bền thực tế hơn 91 giờ liên tục không crash, không rò rỉ bộ nhớ.",
    ]
    for feat in features:
        bp = doc.add_paragraph(feat, style="List Bullet")
        bp.paragraph_format.line_spacing = 1.5

    # Section 2
    doc.add_heading("2. Yêu cầu hệ thống phần cứng và môi trường", level=1)
    p = doc.add_paragraph(
        "Bảng thông số cấu hình phần cứng tối thiểu và khuyến nghị để triển khai trên các thiết bị"
        " Ubuntu Appliance:"
    )
    p.paragraph_format.line_spacing = 1.5

    table1 = doc.add_table(rows=6, cols=3)
    table1.rows[0].cells[0].paragraphs[0].text = "Thành phần"
    table1.rows[0].cells[1].paragraphs[0].text = "Cấu hình tối thiểu"
    table1.rows[0].cells[2].paragraphs[0].text = "Cấu hình khuyến nghị"

    data1 = [
        ("Hệ điều hành", "Ubuntu 20.04 / 22.04 LTS", "Ubuntu 22.04 / 24.04 LTS (x86_64)"),
        ("CPU", "Intel Core i3 / AMD Ryzen 3 (4 Cores)", "Intel Core i5 / AMD Ryzen 5 (8 Cores)"),
        ("RAM", "8 GB DDR4", "16 GB DDR4 trở lên"),
        (
            "Tăng tốc đồ họa",
            "Intel HD Graphics (VAAPI)",
            "Intel UHD / Iris Graphics hỗ trợ VAAPI",
        ),
        ("Ổ cứng lưu trữ", "30 GB SSD còn trống", "60 GB NVMe SSD"),
    ]
    for idx, (comp, req, rec) in enumerate(data1, start=1):
        table1.rows[idx].cells[0].paragraphs[0].text = comp
        table1.rows[idx].cells[1].paragraphs[0].text = req
        table1.rows[idx].cells[2].paragraphs[0].text = rec
    format_table(table1, [2.0, 2.2, 2.3])

    # Section 3
    doc.add_heading("3. Hướng dẫn triển khai tự động 3 bước trên Ubuntu", level=1)
    doc.add_heading("3.1. Bước 1: Sao chép gói cài đặt lên máy chủ Ubuntu", level=2)
    p = doc.add_paragraph(
        "Sử dụng công cụ scp hoặc USB để chuyển file nén tunglam-apriltag-ubuntu-v0.9.0.tar.gz từ"
        " thư mục packages/ sang máy chủ đích:"
    )
    p.paragraph_format.line_spacing = 1.5
    doc.add_paragraph(
        "scp packages/tunglam-apriltag-ubuntu-v0.9.0.tar.gz aubot@<IP_MAY_UBUNTU>:~/"
    )

    doc.add_heading("3.2. Bước 2: Giải nén gói cài đặt", level=2)
    p = doc.add_paragraph("Đăng nhập SSH vào máy chủ Ubuntu và thực hiện giải nén:")
    p.paragraph_format.line_spacing = 1.5
    doc.add_paragraph(
        "tar -xzf tunglam-apriltag-ubuntu-v0.9.0.tar.gz\ncd tunglam-apriltag-ubuntu-v0.9.0"
    )

    doc.add_heading("3.3. Bước 3: Chạy script cài đặt tự động", level=2)
    p = doc.add_paragraph("Thực thi script cài đặt với quyền quản trị sudo:")
    p.paragraph_format.line_spacing = 1.5
    doc.add_paragraph("sudo chmod +x install_ubuntu.sh\nsudo ./install_ubuntu.sh")
    p_steps = doc.add_paragraph(
        "Trình cài đặt sẽ tự động hoàn tất toàn bộ quy trình: cài đặt phụ thuộc APT, tạo user aubot"
        " cấp quyền GPU VAAPI, khởi tạo môi trường Python venv, biên dịch C++ native extension,"
        " sinh token bảo mật và kích hoạt dịch vụ systemd."
    )
    p_steps.paragraph_format.line_spacing = 1.5

    # Section 4
    doc.add_heading("4. Hướng dẫn cấu hình hệ thống", level=1)
    doc.add_heading("4.1. Cấu hình Camera và Vị trí Ô Kho", level=2)
    p = doc.add_paragraph(
        "File cấu hình camera và ô kho chính nằm tại: /opt/tunglam-apriltag/config/monitoring.toml"
    )
    p.paragraph_format.line_spacing = 1.5
    doc.add_paragraph("sudo nano /opt/tunglam-apriltag/config/monitoring.toml")

    doc.add_heading("4.2. Token xác thực và Phân quyền RBAC", level=2)
    p = doc.add_paragraph(
        "File token bảo mật được lưu tại: /etc/tunglam-apriltag/webui.env (được phân quyền bảo vệ"
        " 600).\nHệ thống thiết lập sẵn 2 mã Token mặc định:"
    )
    p.paragraph_format.line_spacing = 1.5
    doc.add_paragraph(
        "- APRILTAG_WEBUI_TOKEN: 1231 — Dùng cho vai trò Vận hành (Operator: xem trạng thái,"
        " xem video camera, lịch sử ô kho).\n- APRILTAG_CAMERA_ADMIN_TOKEN: 123123 — Dùng cho"
        " vai trò Quản trị (Admin: chỉnh sửa ROI, camera, đổi thông số kho, tích hợp MQTT)."
    )

    doc.add_heading(
        "4.3. Cơ chế Lọc Trạng Thái Hai Chiều và Chụp Ảnh Bằng Chứng", level=2
    )
    p_debounce = doc.add_paragraph(
        "Hệ thống tích hợp bộ lọc chống nhiễu quang học hai chiều (Dual-sided Debounce Filter) để"
        " loại bỏ 100% rủi ro báo sai ô trống hoặc rung giật trạng thái:\n"
        "- Chiều EMPTY -> OCCUPIED: Khi đặt hàng che khuất tag, yêu cầu toàn bộ camera quan sát ô"
        " đó phải mất dấu liên tục trong 2.0 giây mới chốt trạng thái có hàng.\n"
        "- Chiều OCCUPIED -> EMPTY: Khi lấy hàng ra khỏi ô, yêu cầu tag phải được nhận diện rõ ràng"
        " và liên tục trong 2.0 giây. Nếu trong khoảng 2.0s này có người/xe đi qua che khuất hoặc"
        " tín hiệu chập chờn, bộ đếm tự động hủy ngay và duy trì trạng thái OCCUPIED.\n"
        "- Đồng bộ chụp ảnh bằng chứng: Ảnh chụp bằng chứng lịch sử ô kho được kích hoạt đúng vào"
        " khoảnh khắc xác nhận trạng thái đạt chuẩn gửi MQTT, hỗ trợ chuỗi dự phòng đa camera"
        " (Multi-Camera Fallback) đảm bảo 100% sự kiện luôn có ảnh chụp thực tế."
    )
    p_debounce.paragraph_format.line_spacing = 1.5

    # Section 5
    doc.add_heading("5. Lệnh quản trị dịch vụ (Systemd Cheatsheet)", level=1)
    table2 = doc.add_table(rows=7, cols=2)
    table2.rows[0].cells[0].paragraphs[0].text = "Tác vụ quản trị"
    table2.rows[0].cells[1].paragraphs[0].text = "Lệnh thực hiện"

    cmds = [
        ("Xem trạng thái dịch vụ", "sudo systemctl status tunglam-apriltag.service"),
        ("Khởi động lại dịch vụ", "sudo systemctl restart tunglam-apriltag.service"),
        ("Dừng dịch vụ", "sudo systemctl stop tunglam-apriltag.service"),
        ("Xem log thời gian thực", "sudo journalctl -u tunglam-apriltag.service -f"),
        (
            "Xem 100 dòng log gần nhất",
            "sudo journalctl -u tunglam-apriltag.service -n 100 --no-pager",
        ),
        ("Sao lưu cấu hình nhanh", "sudo ./scripts/backup_config.sh"),
    ]
    for idx, (task, cmd) in enumerate(cmds, start=1):
        table2.rows[idx].cells[0].paragraphs[0].text = task
        table2.rows[idx].cells[1].paragraphs[0].text = cmd
    format_table(table2, [2.5, 4.0])

    # Section 6
    doc.add_heading("6. Biên bản nghiệm thu và kết quả kiểm định FAT/SAT", level=1)
    p = doc.add_paragraph("Bảng kết quả kiểm định thực tế sau chu kỳ 72h+ soak test:")
    p.paragraph_format.line_spacing = 1.5

    table3 = doc.add_table(rows=6, cols=4)
    table3.rows[0].cells[0].paragraphs[0].text = "STT"
    table3.rows[0].cells[1].paragraphs[0].text = "Chỉ tiêu kiểm định"
    table3.rows[0].cells[2].paragraphs[0].text = "Kết quả đạt được"
    table3.rows[0].cells[3].paragraphs[0].text = "Đánh giá"

    data3 = [
        ("1", "Độ bền tải liên tục (Soak Test)", "Hoạt động 91.1 giờ không gián đoạn", "PASS"),
        ("2", "Độ ổn định tiến trình", "0 Crash, 0 OOM, 0 Service Restart", "PASS"),
        ("3", "Rò rỉ bộ nhớ (Memory Leak)", "Bộ nhớ RSS duy trì ~3.13 GB", "PASS"),
        ("4", "Độ trễ nhận diện (Detector)", "0.01 ms (Lõi C++ Native)", "PASS"),
        ("5", "Bộ kiểm thử tự động", "612/612 Tests Passed (100%)", "PASS"),
    ]
    for idx, row in enumerate(data3, start=1):
        for col_idx, val in enumerate(row):
            table3.rows[idx].cells[col_idx].paragraphs[0].text = val
    format_table(table3, [0.6, 2.6, 2.5, 0.8])

    doc.save(output_path)
    print(f"[OK] Generated Word document: {output_path}")


if __name__ == "__main__":
    out_docx = Path("handover/docs/HUONG_DAN_TRIEN_KHAI_VA_VAN_HANH.docx")
    try:
        build_handover_doc(out_docx)
        cmd = [
            sys.executable,
            "scripts/docx_style_standard.py",
            str(out_docx),
            str(out_docx),
            "--replace-static-toc",
        ]
        subprocess.run(cmd, check=True)
        print(f"[OK] Generated & normalized Word document: {out_docx}")
    except PermissionError:
        temp_docx = Path("handover/docs/HUONG_DAN_TRIEN_KHAI_VA_VAN_HANH_cap_nhat.docx")
        build_handover_doc(temp_docx)
        cmd = [
            sys.executable,
            "scripts/docx_style_standard.py",
            str(temp_docx),
            str(temp_docx),
            "--replace-static-toc",
        ]
        subprocess.run(cmd, check=True)
        print(f"[WARN] File {out_docx} is locked in Word. Saved updated docx to: {temp_docx}")
