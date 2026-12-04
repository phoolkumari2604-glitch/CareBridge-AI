import React, { useState, useEffect, useRef, useCallback } from "react";
import {
  Bell,
  Menu,
  ChevronDown,
  ShieldAlert,
  Activity,
  Stethoscope,
  User,
  Settings,
  LogOut,
  AlertTriangle,
  CheckCircle2,
  CheckCheck,
  Calendar,
  Clock,
  ExternalLink,
  Sun,
  Moon,
  Loader2,
  Sparkles,
  HeartPulse,
} from "lucide-react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../context/AuthContext";
import { useTheme } from "../context/ThemeContext";
import doctorService from "../services/doctorService";
import patientService from "../services/patientService";
import api from "../services/api";
import "./Navbar.css";

function getPageName(pathname) {
  // Staff Routes
  if (pathname === "/staff/dashboard" || pathname.startsWith("/staff/dashboard")) return "Dashboard";
  if (pathname.startsWith("/staff/patients")) return "Patients";
  if (pathname.startsWith("/staff/appointments")) return "Appointments";
  if (pathname.startsWith("/staff/queue")) return "Queue";
  if (pathname.startsWith("/staff/approvals")) return "Approvals";
  if (pathname.startsWith("/staff/doctors")) return "Doctors";
  if (pathname.startsWith("/staff/hospitals")) return "Hospitals";
  if (pathname.startsWith("/staff/notifications")) return "Notifications";
  if (pathname.startsWith("/staff/audit")) return "Audit & Security";

  // Doctor Routes
  if (pathname === "/doctor/dashboard" || pathname.startsWith("/doctor/dashboard")) return "Dashboard";
  if (pathname.startsWith("/doctor/patient-monitoring") || pathname.startsWith("/doctor/patients")) return "Patient Monitoring";
  if (pathname.startsWith("/doctor/appointments")) return "Appointments";
  if (pathname.startsWith("/doctor/approvals")) return "Approvals";
  if (pathname.startsWith("/doctor/records") || pathname.startsWith("/doctor/health-records")) return "Health Records";
  if (pathname.startsWith("/doctor/health-monitoring")) return "PulseView";
  if (pathname.startsWith("/doctor/vitals")) return "Vitals";
  if (pathname.startsWith("/doctor/ai-assistant")) return "AI Assistant";
  if (pathname.startsWith("/doctor/hospitals")) return "Hospitals";
  if (pathname.startsWith("/doctor/earnings") || pathname.startsWith("/doctor/financial-reports")) return "Financial Reports";
  if (pathname.startsWith("/doctor/notifications")) return "Notifications";

  // Patient Routes
  if (pathname === "/patient/dashboard" || pathname.startsWith("/patient/dashboard")) return "Dashboard";
  if (pathname.startsWith("/patient/hospitals")) return "Hospitals";
  if (pathname.startsWith("/patient/doctors")) return "Doctors";
  if (pathname.startsWith("/patient/appointments")) return "Appointments";
  if (pathname.startsWith("/patient/approval")) return "Approvals";
  if (pathname.startsWith("/patient/opd-pass")) return "Digital OPD Pass";
  if (pathname.startsWith("/patient/queue")) return "Live Queue";
  if (pathname.startsWith("/patient/health")) return "Health Records";
  if (pathname.startsWith("/patient/ai-assistant")) return "AI Assistant";
  if (pathname.startsWith("/patient/notifications")) return "Notifications";

  // Shared Routes
  if (pathname.startsWith("/profile")) return "Profile";
  if (pathname.startsWith("/settings")) return "Settings";
  if (pathname.startsWith("/hospitals") || pathname.startsWith("/hospital-dashboard")) return "Hospitals";

  return "Dashboard";
}

function Navbar({ onMenuClick }) {
  const { user, logout } = useAuth();
  const { theme, toggleTheme } = useTheme();
  const location = useLocation();
  const navigate = useNavigate();

  const role = (user?.role || "").toLowerCase();
  const isDoctor = role === "doctor";
  const isStaff = role === "staff" || role === "admin";

  const currentPageName = getPageName(location.pathname);

  // Dropdown States
  const [alertDropdownOpen, setAlertDropdownOpen] = useState(false);
  const [bellDropdownOpen, setBellDropdownOpen] = useState(false);
  const [profileDropdownOpen, setProfileDropdownOpen] = useState(false);

  // Real Data States
  const [unreadCount, setUnreadCount] = useState(0);
  const [notificationsList, setNotificationsList] = useState([]);
  const [notificationsLoading, setNotificationsLoading] = useState(false);
  const [criticalAlerts, setCriticalAlerts] = useState([]);
  const [hasCriticalAlerts, setHasCriticalAlerts] = useState(false);

  // Refs for Click Outside
  const alertRef = useRef(null);
  const bellRef = useRef(null);
  const profileRef = useRef(null);

  // Close all dropdowns when route changes
  useEffect(() => {
    setAlertDropdownOpen(false);
    setBellDropdownOpen(false);
    setProfileDropdownOpen(false);
  }, [location.pathname]);

  // Click Outside and Esc Key Listener
  useEffect(() => {
    function handleClickOutside(e) {
      if (alertRef.current && !alertRef.current.contains(e.target)) {
        setAlertDropdownOpen(false);
      }
      if (bellRef.current && !bellRef.current.contains(e.target)) {
        setBellDropdownOpen(false);
      }
      if (profileRef.current && !profileRef.current.contains(e.target)) {
        setProfileDropdownOpen(false);
      }
    }

    function handleKeyDown(e) {
      if (e.key === "Escape") {
        setAlertDropdownOpen(false);
        setBellDropdownOpen(false);
        setProfileDropdownOpen(false);
      }
    }

    document.addEventListener("mousedown", handleClickOutside);
    document.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      document.removeEventListener("keydown", handleKeyDown);
    };
  }, []);

  // Format relative time helper
  const getRelativeTime = (isoDate) => {
    if (!isoDate) return "Just now";
    try {
      const diffMs = Date.now() - new Date(isoDate).getTime();
      const diffSec = Math.floor(diffMs / 1000);
      if (diffSec < 45) return "Just now";
      const diffMin = Math.floor(diffSec / 60);
      if (diffMin < 60) return `${diffMin}m ago`;
      const diffHr = Math.floor(diffMin / 60);
      if (diffHr < 24) return `${diffHr}h ago`;
      const diffDays = Math.floor(diffHr / 24);
      if (diffDays === 1) return "Yesterday";
      if (diffDays < 7) return `${diffDays}d ago`;
      return new Date(isoDate).toLocaleDateString([], { month: "short", day: "numeric" });
    } catch {
      return "Recent";
    }
  };

  // Filter out test/demo entries
  const isRealNotification = (item) => {
    const text = `${item.title || ""} ${item.message || ""} ${item.patient_name || ""}`.toLowerCase();
    return !text.includes("test patient") && !text.includes("live test") && !text.includes("demo patient");
  };

  // Fetch Real Critical Alerts and Notifications
  const loadAlertsAndNotifications = useCallback(async () => {
    try {
      if (isDoctor || isStaff) {
        // Fetch critical patients
        const patientRes = await patientService.getPatients({ status: "critical", limit: 5 });
        const criticalList = [];
        if (patientRes && patientRes.patients) {
          patientRes.patients.forEach((p) => {
            if (p.telemetry_level === "critical" || p.status === "ALERT") {
              criticalList.push({
                id: p._id || p.id,
                title: `Critical Vitals Alert — ${p.name}`,
                desc: p.telemetry_reason || "Acute physiological threshold breach",
                time: p.last_vitals_time ? new Date(p.last_vitals_time).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }) : "Recent",
                link: isDoctor ? "/doctor/patient-monitoring?status=critical" : "/staff/patients",
              });
            }
          });
        }

        setCriticalAlerts(criticalList);
        setHasCriticalAlerts(criticalList.length > 0);

        // Fetch notifications
        try {
          setNotificationsLoading(true);
          const res = await api.get("/notifications/?limit=20");
          const items = Array.isArray(res.data) ? res.data : (res.data?.notifications || []);
          const cleanItems = items.filter(isRealNotification);
          setNotificationsList(cleanItems);
          const unread = cleanItems.filter((n) => !n.is_read).length;
          setUnreadCount(unread);
        } catch {
          // If network error, preserve clean state
          setNotificationsList((prev) => prev.filter(isRealNotification));
        } finally {
          setNotificationsLoading(false);
        }
      } else if (user) {
        // Patient role notifications
        try {
          setNotificationsLoading(true);
          const patientId = user?.patient_id || user?.id;
          const res = await api.get(`/notifications/?patient_id=${patientId}&limit=20`);
          const items = Array.isArray(res.data) ? res.data : (res.data?.notifications || []);
          const cleanItems = items.filter(isRealNotification);
          setNotificationsList(cleanItems);
          const unread = cleanItems.filter((n) => !n.is_read).length;
          setUnreadCount(unread);
        } catch {
          setNotificationsList((prev) => prev.filter(isRealNotification));
        } finally {
          setNotificationsLoading(false);
        }
      }
    } catch (err) {
      console.warn("Navbar background alert check:", err?.message);
    }
  }, [isDoctor, isStaff, user]);

  useEffect(() => {
    // Listen for real-time critical alert events dispatched by live SSE
    const handleCriticalAlertEvent = (e) => {
      const detail = e.detail;
      if (detail) {
        const notifItem = {
          id: `crit_${Date.now()}`,
          _id: `crit_${Date.now()}`,
          title: detail.title || "Critical Safety Threshold Breach",
          message: detail.message || "A critical physiological parameter exceeded safe limits.",
          notification_type: "CRITICAL_ALERT",
          type: "CRITICAL_ALERT",
          is_read: false,
          created_at: detail.time || new Date().toISOString(),
        };
        setNotificationsList((prev) => [notifItem, ...prev]);
        setUnreadCount((prev) => prev + 1);
      }
    };

    window.addEventListener("carebridge:critical_alert", handleCriticalAlertEvent);
    return () => window.removeEventListener("carebridge:critical_alert", handleCriticalAlertEvent);
  }, []);

  useEffect(() => {
    loadAlertsAndNotifications();
    const interval = setInterval(loadAlertsAndNotifications, 30000); // 30s real-time polling fallback
    return () => clearInterval(interval);
  }, [loadAlertsAndNotifications]);

  // Mark single notification as read & navigate
  const handleNotificationClick = async (notif) => {
    const notifId = notif._id || notif.id;
    if (!notif.is_read && notifId) {
      try {
        await api.put(`/notifications/${notifId}`, { is_read: true });
        setNotificationsList((prev) =>
          prev.map((n) => ((n._id || n.id) === notifId ? { ...n, is_read: true } : n))
        );
        setUnreadCount((prev) => Math.max(0, prev - 1));
      } catch (err) {
        console.warn("Could not mark notification as read:", err);
      }
    }
    setBellDropdownOpen(false);

    // Contextual routing based on notification type
    const typeStr = (notif.notification_type || notif.type || "").toUpperCase();
    if (typeStr.includes("EMERGENCY") || typeStr.includes("ALERT") || typeStr.includes("VITAL")) {
      navigate(isDoctor ? "/doctor/patient-monitoring" : "/staff/patients");
    } else if (typeStr.includes("APPOINTMENT")) {
      navigate(isDoctor ? "/doctor/appointments" : "/staff/appointments");
    } else if (typeStr.includes("APPROVAL")) {
      navigate(isDoctor ? "/doctor/approvals" : "/staff/approvals");
    } else if (typeStr.includes("QUEUE")) {
      navigate("/staff/queue");
    } else {
      navigate(allNotificationsLink);
    }
  };

  // Mark all notifications as read
  const handleMarkAllRead = async () => {
    try {
      await api.put("/notifications/mark-all-read");
      setNotificationsList((prev) => prev.map((n) => ({ ...n, is_read: true })));
      setUnreadCount(0);
    } catch (err) {
      console.warn("Failed to mark all as read:", err);
    }
  };

  const brandLink = isDoctor
    ? "/doctor/dashboard"
    : isStaff
    ? "/staff/dashboard"
    : "/patient/dashboard";

  const allNotificationsLink = isDoctor
    ? "/doctor/notifications"
    : isStaff
    ? "/staff/notifications"
    : "/patient/notifications";

  return (
    <header className="app-navbar">
      {/* ============================================================ */}
      {/* LEFT: LOGO + "CareBridge AI" (NO WRAPPING) + CURRENT PAGE NAME */}
      {/* ============================================================ */}
      <div className="navbar-left">
        <button
          className="mobile-menu-btn"
          onClick={onMenuClick}
          aria-label="Open navigation menu"
        >
          <Menu size={20} />
        </button>

        <Link to={brandLink} className="navbar-brand-link">
          <div className="navbar-brand-icon-box">
            <HeartPulse size={19} />
          </div>
          <span className="navbar-brand-title">
            CareBridge <span className="navbar-brand-ai">AI</span>
            {role !== "patient" && <span className="navbar-brand-badge">Clinical</span>}
          </span>
        </Link>

        {/* Current Page Name Next to Logo */}
        <div className="navbar-page-indicator">
          <span className="navbar-page-divider" />
          <span className="navbar-current-page-name">{currentPageName}</span>
        </div>
      </div>

      {/* ============================================================ */}
      {/* RIGHT: CRITICAL ALERT PILL, NOTIFICATION BELL, PROFILE */}
      {/* ============================================================ */}
      <div className="navbar-right">
        {/* 1. CRITICAL ALERT BUTTON & DROPDOWN */}
        {(hasCriticalAlerts || isStaff || isDoctor) && (
          <div className="navbar-alert-container" ref={alertRef}>
            <button
              className={`navbar-critical-alert-btn ${alertDropdownOpen ? "is-active" : ""}`}
              onClick={() => {
                setAlertDropdownOpen(!alertDropdownOpen);
                setBellDropdownOpen(false);
                setProfileDropdownOpen(false);
              }}
              aria-label="View Critical Alerts"
              title="Critical Clinical Alerts"
            >
              <span className="alert-pulse-dot" />
              <ShieldAlert size={15} />
              <span className="alert-label-text">Critical Alert</span>
              {criticalAlerts.length > 0 && (
                <span className="alert-count-tag">{criticalAlerts.length}</span>
              )}
            </button>

            {alertDropdownOpen && (
              <div className="nav-dropdown-menu alerts-dropdown" role="menu">
                <div className="dropdown-header-bar">
                  <strong>Critical Emergency Alerts</strong>
                  <span className="dropdown-header-tag tag-danger">
                    {criticalAlerts.length} Active
                  </span>
                </div>

                <div className="dropdown-items-list">
                  {criticalAlerts.length > 0 ? (
                    criticalAlerts.map((alert) => (
                      <Link
                        key={alert.id}
                        to={alert.link}
                        className="dropdown-item-row"
                        onClick={() => setAlertDropdownOpen(false)}
                      >
                        <div className="dropdown-item-icon icon-alert">
                          <AlertTriangle size={15} />
                        </div>
                        <div className="dropdown-item-content">
                          <strong className="dropdown-item-title">{alert.title}</strong>
                          <span className="dropdown-item-desc">{alert.desc}</span>
                          <span className="dropdown-item-time">{alert.time}</span>
                        </div>
                      </Link>
                    ))
                  ) : (
                    <div className="dropdown-empty-state">
                      <CheckCircle2 size={24} className="text-success" style={{ margin: "0 auto 8px" }} />
                      <p>No active critical emergencies.</p>
                    </div>
                  )}
                </div>

                <Link
                  to={isDoctor ? "/doctor/patient-monitoring?status=critical" : "/staff/patients"}
                  className="dropdown-footer-link"
                  onClick={() => setAlertDropdownOpen(false)}
                >
                  View Patient Telemetry Registry →
                </Link>
              </div>
            )}
          </div>
        )}

        {/* 2. NOTIFICATION BELL & DROPDOWN */}
        <div className="navbar-bell-container" ref={bellRef}>
          <button
            className={`navbar-bell-btn ${bellDropdownOpen ? "is-active" : ""}`}
            onClick={() => {
              setBellDropdownOpen(!bellDropdownOpen);
              setAlertDropdownOpen(false);
              setProfileDropdownOpen(false);
            }}
            aria-label="View Notifications"
            title="Notifications"
          >
            <Bell size={18} />
            {unreadCount > 0 && (
              <span className="bell-unread-badge">
                {unreadCount > 9 ? "9+" : unreadCount}
              </span>
            )}
          </button>

          {bellDropdownOpen && (
            <div className="nav-dropdown-menu notifications-dropdown" role="menu">
              <div className="dropdown-header-bar">
                <div className="dropdown-header-title-box">
                  <strong>Clinical Notifications</strong>
                  {unreadCount > 0 && (
                    <span className="dropdown-header-tag">
                      {unreadCount} Unread
                    </span>
                  )}
                </div>
                {unreadCount > 0 && (
                  <button
                    className="dropdown-mark-all-btn"
                    onClick={handleMarkAllRead}
                    title="Mark all as read"
                  >
                    <CheckCheck size={14} />
                    <span>Mark all read</span>
                  </button>
                )}
              </div>

              <div className="dropdown-items-list">
                {notificationsLoading && notificationsList.length === 0 ? (
                  <div className="dropdown-empty-state">
                    <Loader2 size={24} className="spin-icon" style={{ margin: "0 auto 8px" }} />
                    <p>Syncing notifications...</p>
                  </div>
                ) : notificationsList.length > 0 ? (
                  notificationsList.map((notif) => {
                    const typeStr = (notif.notification_type || notif.type || "").toUpperCase();
                    const isAlert = typeStr.includes("EMERGENCY") || typeStr.includes("ALERT") || typeStr.includes("CRITICAL");
                    const isApt = typeStr.includes("APPOINTMENT");
                    const isApproval = typeStr.includes("APPROVAL");
                    const isVitals = typeStr.includes("VITAL") || typeStr.includes("HEALTH");

                    return (
                      <div
                        key={notif._id || notif.id || Math.random()}
                        className={`dropdown-item-row ${!notif.is_read ? "unread" : ""}`}
                        onClick={() => handleNotificationClick(notif)}
                        role="button"
                        tabIndex={0}
                        onKeyDown={(e) => {
                          if (e.key === "Enter" || e.key === " ") {
                            handleNotificationClick(notif);
                          }
                        }}
                      >
                        <div
                          className={`dropdown-item-icon ${
                            isAlert ? "icon-alert" : isApt ? "icon-apt" : isApproval ? "icon-approval" : "icon-info"
                          }`}
                        >
                          {isAlert ? (
                            <AlertTriangle size={15} />
                          ) : isApt ? (
                            <Calendar size={15} />
                          ) : isApproval ? (
                            <CheckCheck size={15} />
                          ) : isVitals ? (
                            <Activity size={15} />
                          ) : (
                            <Activity size={15} />
                          )}
                        </div>
                        <div className="dropdown-item-content">
                          <div className="dropdown-item-title-row">
                            <strong className="dropdown-item-title">
                              {notif.title || "Notification"}
                            </strong>
                            {!notif.is_read && <span className="unread-dot" title="Unread" />}
                          </div>
                          <span className="dropdown-item-desc">
                            {notif.message || notif.detail || ""}
                          </span>
                          <span className="dropdown-item-time">
                            {getRelativeTime(notif.created_at)}
                          </span>
                        </div>
                      </div>
                    );
                  })
                ) : (
                  <div className="dropdown-empty-state">
                    <Sparkles size={24} className="text-muted" style={{ margin: "0 auto 8px" }} />
                    <p>You're all caught up!</p>
                    <span style={{ fontSize: "11px", color:"#2B2B2B" }}>No active unread clinical notifications.</span>
                  </div>
                )}
              </div>

              <div className="dropdown-footer-actions">
                <Link
                  to={allNotificationsLink}
                  className="dropdown-footer-link"
                  onClick={() => setBellDropdownOpen(false)}
                >
                  View All Notifications →
                </Link>
              </div>
            </div>
          )}
        </div>

        {/* 3. THEME TOGGLE BUTTON */}
        <button
          className="navbar-theme-toggle-btn"
          onClick={toggleTheme}
          aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
          title={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
        >
          {theme === "dark" ? (
            <Sun size={18} className="theme-toggle-icon sun" />
          ) : (
            <Moon size={18} className="theme-toggle-icon moon" />
          )}
        </button>

        {/* 4. STAFF ADMIN / DOCTOR PROFILE DROPDOWN */}
        <div className="navbar-profile-container" ref={profileRef}>
          <button
            className={`navbar-profile-btn ${profileDropdownOpen ? "is-active" : ""}`}
            onClick={() => {
              setProfileDropdownOpen(!profileDropdownOpen);
              setAlertDropdownOpen(false);
              setBellDropdownOpen(false);
            }}
            aria-label="User Profile Menu"
          >
            <div className="nav-avatar-circle" style={{ overflow: "hidden", position: "relative" }}>
              {user?.avatar || user?.photo || user?.profile_picture ? (
                <img
                  src={user?.avatar || user?.photo || user?.profile_picture}
                  alt={user?.name || "User Avatar"}
                  style={{ width: "100%", height: "100%", objectFit: "cover", borderRadius: "50%" }}
                />
              ) : (
                user?.name ? user.name.charAt(0).toUpperCase() : isStaff ? "S" : isDoctor ? "D" : "P"
              )}
            </div>

            <div className="nav-user-text-col">
              <strong className="nav-username">
                {user?.name || (isStaff ? "Staff Admin" : isDoctor ? "Doctor" : "Patient")}
              </strong>
              <span className="nav-user-role-badge">
                {isStaff ? "Staff Admin" : isDoctor ? "MD / Specialist" : "Patient"}
              </span>
            </div>

            <ChevronDown size={14} className="nav-chevron-icon" />
          </button>

          {profileDropdownOpen && (
            <div className="nav-dropdown-menu profile-dropdown" role="menu">
              <div className="profile-dropdown-user-header">
                <strong>{user?.name || (isStaff ? "Staff Admin" : isDoctor ? "Doctor" : "Patient")}</strong>
                <span>{user?.email || ""}</span>
              </div>

              <div className="profile-dropdown-links">
                <Link
                  to="/profile"
                  className="profile-dropdown-link"
                  onClick={() => setProfileDropdownOpen(false)}
                >
                  <User size={15} />
                  <span>My Profile</span>
                </Link>

                <Link
                  to="/settings"
                  className="profile-dropdown-link"
                  onClick={() => setProfileDropdownOpen(false)}
                >
                  <Settings size={15} />
                  <span>System Settings</span>
                </Link>

                <button
                  className="profile-dropdown-link logout-btn"
                  onClick={() => {
                    setProfileDropdownOpen(false);
                    logout();
                  }}
                >
                  <LogOut size={15} />
                  <span>Sign Out</span>
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}

export default Navbar;