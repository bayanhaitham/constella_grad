"use client";

import Link from "next/link";
import { Bell, Plus } from "lucide-react";
import { firstName, greeting } from "./dashboard-utils";

export default function DashboardHeader({
  user,
  isManager,
  subtitle,
  unreadCount = 0,
  onCreateProject,
}) {
  return (
    <header className="co-header">
      <div className="co-header-copy">
        <h1>
          {greeting()}, {firstName(user)}
        </h1>
        <p>{subtitle}</p>
      </div>
      <div className="co-header-actions">
        <Link
          href="/notifications"
          className="co-icon-action"
          aria-label={
            unreadCount > 0
              ? `Open notifications, ${unreadCount} unread`
              : "Open notifications"
          }
        >
          <Bell size={18} />
          {unreadCount > 0 ? (
            <span className="co-notification-count">{unreadCount > 99 ? "99+" : unreadCount}</span>
          ) : null}
        </Link>
        {isManager ? (
          <button type="button" className="co-btn co-btn-primary" onClick={onCreateProject}>
            <Plus size={16} />
            Create Project
          </button>
        ) : null}
      </div>
    </header>
  );
}
