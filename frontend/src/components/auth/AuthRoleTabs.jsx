import React from "react";
import { User, Stethoscope, Users, ShieldCheck } from "lucide-react";
import "./AuthRoleTabs.css";

const ROLES = [
  { id: "PATIENT", label: "Patient", icon: User },
  { id: "DOCTOR", label: "Doctor", icon: Stethoscope },
  { id: "STAFF", label: "Staff", icon: Users },
  { id: "ADMIN", label: "Admin", icon: ShieldCheck },
];

export default function AuthRoleTabs({ activeRole, onSelectRole }) {
  const current = (activeRole || "PATIENT").toUpperCase();

  return (
    <div className="cb-auth-role-tabs-bar" role="tablist" aria-label="Account role selection">
      {ROLES.map(({ id, label, icon: Icon }) => {
        const isActive = current === id;
        return (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={isActive}
            className={`cb-auth-role-tab ${isActive ? "active" : ""}`}
            onClick={() => onSelectRole && onSelectRole(id)}
          >
            <Icon size={16} className="cb-auth-role-tab-icon" aria-hidden="true" />
            <span className="cb-auth-role-tab-text">{label}</span>
          </button>
        );
      })}
    </div>
  );
}
