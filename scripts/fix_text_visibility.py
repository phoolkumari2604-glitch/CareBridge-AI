import re
import os
import sys

def replace_in_file(file_path, replacements):
    if not os.path.exists(file_path):
        print(f"File not found: {file_path}")
        return False
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()
    
    orig = content
    for pattern, repl in replacements:
        if isinstance(pattern, str):
            content = content.replace(pattern, repl)
        else:
            content = pattern.sub(repl, content)
            
    if content != orig:
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"Updated: {file_path}")
        return True
    else:
        print(f"No changes needed: {file_path}")
        return False

def append_if_not_present(file_path, block, check_str):
    if not os.path.exists(file_path):
        return
    with open(file_path, "r", encoding="utf-8") as f:
        content = f.read()
    if check_str in content:
        return
    with open(file_path, "a", encoding="utf-8") as f:
        f.write("\n" + block + "\n")
    print(f"Appended block to: {file_path}")

def run():
    base_dir = os.path.abspath(".")
    
    # 1. components.css
    comp_path = os.path.join(base_dir, "frontend", "src", "styles", "components.css")
    if os.path.exists(comp_path):
        with open(comp_path, "r", encoding="utf-8") as f:
            c = f.read()
        # Replace .icon-button color: #FFFFFF when not hovered
        # Find icon-button definitions
        c = re.sub(
            r'(\.icon-button\s*\{[^}]*?color:\s*)#FFFFFF;',
            r'\1#4B5563;',
            c
        )
        # .logout-button color: #FFFFFF -> #4B5563
        c = re.sub(
            r'(\.logout-button\s*\{[^}]*?color:\s*)#FFFFFF;',
            r'\1#4B5563;',
            c
        )
        # .sidebar-brand-icon background: #FAF8F5;\s*color:\s*#FFFFFF;
        c = re.sub(
            r'(\.sidebar-brand-icon\s*\{[^}]*?background:\s*)#FAF8F5;(\s*color:\s*)#FFFFFF;',
            r'\1#277C99;\2#FFFFFF;',
            c
        )
        # .text-button
        c = re.sub(
            r'(\.text-button\s*\{[^}]*?color:\s*)#FFFFFF;',
            r'\1#277C99;',
            c
        )
        # Stat cards
        c = re.sub(
            r'(\.stat-label\s*\{[^}]*?color:\s*)(?:var\(--text-muted\)|#[0-9a-fA-F]{3,6});',
            r'\1#4B5563;',
            c
        )
        c = re.sub(
            r'(\.stat-value\s*\{[^}]*?color:\s*)(?:var\(--text-primary\)|#[0-9a-fA-F]{3,6});',
            r'\1#1F2937;',
            c
        )
        with open(comp_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated components.css")

    # 2. Vitals.css
    vitals_path = os.path.join(base_dir, "frontend", "src", "pages", "doctor", "Vitals.css")
    if os.path.exists(vitals_path):
        with open(vitals_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = c.replace("--vt-tx: #FFFFFF;", "--vt-tx: #1F2937;")
        c = c.replace("--vt-mut: #94A3B8;", "--vt-mut: #4B5563;")
        if '[data-theme="dark"] .vitals-page-layout' not in c:
            c += """
/* Dark mode overrides for Vitals */
[data-theme="dark"] .vitals-page-layout,
.dark-theme .vitals-page-layout,
.dark .vitals-page-layout {
  --vt-bg: #0F172A;
  --vt-card: #1E293B;
  --vt-tx: #F8FAFC;
  --vt-mut: #94A3B8;
  --vt-bd: #334155;
}
[data-theme="dark"] .vitals-header-card {
  background: #1E293B;
  border-color: #334155;
}
"""
        with open(vitals_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated Vitals.css")

    # 3. HealthMonitoring.css
    hm_path = os.path.join(base_dir, "frontend", "src", "pages", "doctor", "HealthMonitoring.css")
    if os.path.exists(hm_path):
        with open(hm_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = c.replace("--hm-tx: #FFFFFF;", "--hm-tx: #1F2937;")
        c = c.replace("--hm-mut: #94A3B8;", "--hm-mut: #4B5563;")
        if '[data-theme="dark"] .hm' not in c:
            c += """
/* Dark mode overrides for Health Monitoring */
[data-theme="dark"] .hm,
.dark-theme .hm,
.dark .hm {
  --hm-bg: #0F172A;
  --hm-card: #1E293B;
  --hm-tx: #F8FAFC;
  --hm-mut: #94A3B8;
  --hm-bd: #334155;
}
"""
        with open(hm_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated HealthMonitoring.css")

    # 4. HealthRecords.css
    hr_path = os.path.join(base_dir, "frontend", "src", "pages", "doctor", "HealthRecords.css")
    if os.path.exists(hr_path):
        with open(hr_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = c.replace("--hr-text-primary: #FFFFFF;", "--hr-text-primary: #1F2937;")
        c = c.replace("--hr-text-secondary: #94A3B8;", "--hr-text-secondary: #4B5563;")
        c = c.replace("--hr-text-muted: #64748B;", "--hr-text-muted: #4B5563;")
        if '[data-theme="dark"]' not in c:
            c += """
/* Dark mode overrides for Health Records */
[data-theme="dark"],
.dark-theme,
.dark {
  --hr-bg-canvas: #0F172A;
  --hr-bg-card: #1E293B;
  --hr-bg-card-hover: #1E293B;
  --hr-border: #334155;
  --hr-text-primary: #F8FAFC;
  --hr-text-secondary: #CBD5E1;
  --hr-text-muted: #94A3B8;
}
[data-theme="dark"] .date-picker-popover-card,
.dark-theme .date-picker-popover-card,
[data-theme="dark"] .modal-container,
.dark-theme .modal-container {
  background: #1E293B;
  border-color: #334155;
  color: #F8FAFC;
}
"""
        with open(hr_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated HealthRecords.css")

    # 5. DoctorEarnings.css
    de_path = os.path.join(base_dir, "frontend", "src", "pages", "doctor", "DoctorEarnings.css")
    if os.path.exists(de_path):
        with open(de_path, "r", encoding="utf-8") as f:
            c = f.read()
        # .status-tab-btn inactive color
        c = re.sub(
            r'(\.status-tab-btn\s*\{[^}]*?color:\s*)#FFFFFF;',
            r'\1#4B5563;',
            c
        )
        c = re.sub(r'(\.kpi-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;', c)
        c = re.sub(r'(\.kpi-value-row\s+h2\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;', c)
        c = re.sub(r'(\.kpi-subtext\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;', c)
        c = re.sub(r'(\.earnings-header\s+h1\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;', c)
        c = re.sub(r'(\.earnings-header\s+p\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;', c)
        c = re.sub(r'(\.last-sync-tag\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;', c)
        with open(de_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated DoctorEarnings.css")

    # 6. Doctor Appointments.css
    d_app_path = os.path.join(base_dir, "frontend", "src", "pages", "doctor", "Appointments.css")
    if os.path.exists(d_app_path):
        with open(d_app_path, "r", encoding="utf-8") as f:
            c = f.read()
        # Inactive tabs
        c = re.sub(r'(\.doctor-appointment-tabs\s+button\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.doctor-appointment-stat\s+strong\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;', c)
        c = re.sub(r'(\.doctor-appointment-stat\s+span\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;', c)
        with open(d_app_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated doctor/Appointments.css")

    # 7. DoctorDashboard.css
    dd_path = os.path.join(base_dir, "frontend", "src", "pages", "doctor", "DoctorDashboard.css")
    if os.path.exists(dd_path):
        with open(dd_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.schedule-tab-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.kpi-value-wrap\s+h2\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;', c)
        c = re.sub(r'(\.kpi-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;', c)
        c = re.sub(r'(\.kpi-subtext\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;', c)
        with open(dd_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated DoctorDashboard.css")

    # 8. Doctor Approvals.css
    d_appr_path = os.path.join(base_dir, "frontend", "src", "pages", "doctor", "Approvals.css")
    if os.path.exists(d_appr_path):
        with open(d_appr_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.clear-search-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.filter-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        with open(d_appr_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated doctor/Approvals.css")

    # 9. DoctorAIAssistant.css
    d_ai_path = os.path.join(base_dir, "frontend", "src", "pages", "doctor", "DoctorAIAssistant.css")
    if os.path.exists(d_ai_path):
        with open(d_ai_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.collapse-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.chip-remove-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.att-action-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        with open(d_ai_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated DoctorAIAssistant.css")

    # 10. PatientMonitoring.css
    pm_path = os.path.join(base_dir, "frontend", "src", "pages", "doctor", "PatientMonitoring.css")
    if os.path.exists(pm_path):
        with open(pm_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.stat-card-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;', c)
        c = re.sub(r'(\.stat-card-count\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;', c)
        c = re.sub(r'(\.stat-card-sub\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;', c)
        with open(pm_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated PatientMonitoring.css")

    # 11. Patient Appointments.css
    p_app_path = os.path.join(base_dir, "frontend", "src", "pages", "patient", "Appointments.css")
    if os.path.exists(p_app_path):
        with open(p_app_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.tab-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        with open(p_app_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated patient/Appointments.css")

    # 12. Patient Health.css
    p_h_path = os.path.join(base_dir, "frontend", "src", "pages", "patient", "Health.css")
    if os.path.exists(p_h_path):
        with open(p_h_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.tf-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(body\.light-theme\s+\.tf-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.modal-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.btn-cancel\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        with open(p_h_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated patient/Health.css")

    # 13. Patient MedicineAssistant.css
    p_med_path = os.path.join(base_dir, "frontend", "src", "pages", "patient", "MedicineAssistant.css")
    if os.path.exists(p_med_path):
        with open(p_med_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.med-lang-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.med-tab-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        with open(p_med_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated MedicineAssistant.css")

    # 14. Patient Doctors.css
    p_doc_path = os.path.join(base_dir, "frontend", "src", "pages", "patient", "Doctors.css")
    if os.path.exists(p_doc_path):
        with open(p_doc_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.clear-search-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.modal-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        with open(p_doc_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated patient/Doctors.css")

    # 15. DigitalOPDPass.css & digitalOPDPassManager.css
    for fname in ["DigitalOPDPass.css", "digitalOPDPassManager.css"]:
        fpath = os.path.join(base_dir, "frontend", "src", "pages", "patient", fname)
        if os.path.exists(fpath):
            with open(fpath, "r", encoding="utf-8") as f:
                c = f.read()
            c = re.sub(r'(\.otp-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
            c = re.sub(r'(\.otp-resend-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
            c = re.sub(r'(\.close-cam-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(c)
            print(f"Updated {fname}")

    # 16. Patient Notifications.css
    p_notif_path = os.path.join(base_dir, "frontend", "src", "pages", "patient", "Notifications.css")
    if os.path.exists(p_notif_path):
        with open(p_notif_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.modal-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.btn-cancel\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        with open(p_notif_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated patient/Notifications.css")

    # 17. Patient AIAssistant.css
    p_ai_path = os.path.join(base_dir, "frontend", "src", "pages", "patient", "AIAssistant.css")
    if os.path.exists(p_ai_path):
        with open(p_ai_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.camera-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.cam-retry-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.cam-tool-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.msg-feedback-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        with open(p_ai_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated patient/AIAssistant.css")

    # 18. liveQueueManager.css
    lq_path = os.path.join(base_dir, "frontend", "src", "components", "patient", "queue", "liveQueueManager.css")
    if os.path.exists(lq_path):
        with open(lq_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.close-expanded-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        c = re.sub(r'(\.modal-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;', c)
        with open(lq_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated liveQueueManager.css")

    # 19. AdminDashboard.css
    admin_d_path = os.path.join(base_dir, "frontend", "src", "pages", "admin", "AdminDashboard.css")
    if os.path.exists(admin_d_path):
        with open(admin_d_path, "r", encoding="utf-8") as f:
            c = f.read()
        c = re.sub(r'(\.admin-stat-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;', c)
        c = re.sub(r'(\.admin-stat-val\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;', c)
        with open(admin_d_path, "w", encoding="utf-8") as f:
            f.write(c)
        print("Updated AdminDashboard.css")

    # 20. Staff stylesheets
    staff_files = [
        ("StaffDashboard.css", [
            (r'(\.card-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;'),
            (r'(\.card-header\s+h2\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;'),
            (r'(\.stat-icon-box\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#277C99;')
        ]),
        ("Appointments.css", [
            (r'(\.stat-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;'),
            (r'(\.stat-value\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;'),
            (r'(\.search-clear-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;'),
            (r'(\.modal-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ]),
        ("Approvals.css", [
            (r'(\.app-stat-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;'),
            (r'(\.app-stat-value\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;')
        ]),
        ("AuditSecurity.css", [
            (r'(\.audit-stat-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;'),
            (r'(\.audit-stat-value\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;'),
            (r'(\.drawer-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ]),
        ("Doctors.css", [
            (r'(\.doc-stat-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;'),
            (r'(\.doc-stat-value\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;')
        ]),
        ("Patients.css", [
            (r'(\.kpi-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;'),
            (r'(\.kpi-number\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;'),
            (r'(\.btn-page-number\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;'),
            (r'(\.search-clear-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;'),
            (r'(\.modal-close-icon-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ]),
        ("Queue.css", [
            (r'(\.q-stat-label\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#4B5563;'),
            (r'(\.q-stat-value\s*\{[^}]*?color:\s*)#[0-9a-fA-F]{3,6};', r'\1#1F2937;')
        ])
    ]
    for fname, patterns in staff_files:
        fpath = os.path.join(base_dir, "frontend", "src", "pages", "staff", fname)
        if os.path.exists(fpath):
            with open(fpath, "r", encoding="utf-8") as f:
                c = f.read()
            for p, r in patterns:
                c = re.sub(p, r, c)
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(c)
            print(f"Updated staff/{fname}")

    # 21. Common and shared files
    shared_files = [
        ("frontend/src/components/auth/loginView.css", [
            (r'(\.cb-login-eye-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ]),
        ("frontend/src/components/common/PhotoEditModal.css", [
            (r'(\.photo-tab-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ]),
        ("frontend/src/components/common/CameraModal.css", [
            (r'(\.camera-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;'),
            (r'(\.cam-tool-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ]),
        ("frontend/src/components/common/PatientDocumentsModal.css", [
            (r'(\.patient-docs-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ]),
        ("frontend/src/components/dashboard/HospitalMap.css", [
            (r'(\.cb-clear-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ]),
        ("frontend/src/pages/shared/HospitalDashboard.css", [
            (r'(\.clear-all-text-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;'),
            (r'(\.drawer-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;'),
            (r'(\.modal-close-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ]),
        ("frontend/src/pages/shared/Profile.css", [
            (r'(\.copy-mini-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ]),
        ("frontend/src/pages/shared/Settings.css", [
            (r'(\.tab-btn\s*\{[^}]*?color:\s*)#FFFFFF;', r'\1#4B5563;')
        ])
    ]
    for rel_path, patterns in shared_files:
        fpath = os.path.join(base_dir, rel_path.replace("/", os.sep))
        if os.path.exists(fpath):
            with open(fpath, "r", encoding="utf-8") as f:
                c = f.read()
            for p, r in patterns:
                c = re.sub(p, r, c)
            with open(fpath, "w", encoding="utf-8") as f:
                f.write(c)
            print(f"Updated {rel_path}")

    print("ALL REPLACEMENTS COMPLETED!")

if __name__ == "__main__":
    run()
