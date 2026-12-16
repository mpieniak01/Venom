"use client";

import { useEffect, useRef, useState, useCallback } from "react";
import type {
  CalendarEvent,
  CreateEventRequest,
  CreateEventResponse,
  EventsResponse,
} from "@/lib/types";
import { CalendarView } from "./calendar-view";
import { EventForm } from "./event-form";
import { Button } from "@/components/ui/button";
import { SectionHeading } from "@/components/ui/section-heading";
import { cn } from "@/lib/utils";
import { Calendar } from "lucide-react";
import { useTranslation } from "@/lib/i18n";
import { createBrowserUuid } from "@/lib/optional-modules/transport";

export function CalendarHome() {
  const t = useTranslation();
  const [events, setEvents] = useState<CalendarEvent[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [showForm, setShowForm] = useState(false);
  const [timeRangeHours, setTimeRangeHours] = useState(24);
  const pendingKeys = useRef(new Map<string, string>());

  const fetchEvents = useCallback(async () => {
    try {
      setLoading(true);
      setError(null);
      const response = await fetch(
        `/api/v1/calendar/events?time_min=now&hours=${timeRangeHours}`
      );

      if (!response.ok) {
        if (response.status === 503) {
          setError(t("calendar.errors.no_config"));
        } else {
          throw new Error(`HTTP ${response.status}`);
        }
        return;
      }

      const data: EventsResponse = await response.json();
      setEvents(data.events);
    } catch (err) {
      setError(err instanceof Error ? err.message : t("calendar.errors.fetch_failed"));
    } finally {
      setLoading(false);
    }
  }, [timeRangeHours, t]);

  const handleCreateEvent = async (eventData: CreateEventRequest) => {
    const body = JSON.stringify(eventData);
    const key = pendingKeys.current.get(body) ?? createBrowserUuid();
    pendingKeys.current.set(body, key);
    try {
      const response = await fetch("/api/v1/calendar/event", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          "Idempotency-Key": key,
        },
        body,
      });

      if (!response.ok) {
        const error = await response.json();
        throw new Error(error.detail || `HTTP ${response.status}`);
      }

      const result: CreateEventResponse | null = await response.json();
      if (result?.status !== "success") {
        if (result?.status === "unconfirmed" && result.event_id) {
          throw new Error(t("calendar.errors.event_unconfirmed", { id: result.event_id }));
        }
        throw new Error(result?.message || t("calendar.errors.create_failed"));
      }

      pendingKeys.current.delete(body);
      await fetchEvents();
      setShowForm(false);
    } catch (err) {
      console.error("Failed to create calendar event:", err);
      throw err; // Let EventForm handle the error
    }
  };

  useEffect(() => {
    fetchEvents();
  }, [fetchEvents]);

  return (
    <div className="console-screen space-y-6">
      <SectionHeading
        eyebrow={t("calendar.page.eyebrow")}
        title={t("calendar.page.title")}
        description={t("calendar.page.description")}
        as="h1"
        size="lg"
        rightSlot={
          <div className="flex items-center gap-3">
            <Button
              onClick={() => setShowForm(!showForm)}
              variant="secondary"
              size="sm"
              className="bg-emerald-600 text-white hover:bg-emerald-700"
            >
              {showForm ? t("calendar.actions.cancel") : t("calendar.actions.new_event")}
            </Button>
            <Calendar className="page-heading-icon" />
          </div>
        }
      />

      {/* Time Range Filter */}
      <div className="flex gap-2">
        <Button
          onClick={() => setTimeRangeHours(8)}
          size="xs"
          variant="ghost"
          className={cn(
            "rounded-lg px-3 py-1.5 text-sm",
            timeRangeHours === 8
              ? "bg-emerald-600 text-white hover:bg-emerald-600"
              : "bg-zinc-800 text-zinc-400 hover:bg-zinc-700"
          )}
        >
          {t("calendar.filters.hours_8")}
        </Button>
        <Button
          onClick={() => setTimeRangeHours(24)}
          size="xs"
          variant="ghost"
          className={cn(
            "rounded-lg px-3 py-1.5 text-sm",
            timeRangeHours === 24
              ? "bg-emerald-600 text-white hover:bg-emerald-600"
              : "bg-zinc-800 text-zinc-400 hover:bg-zinc-700"
          )}
        >
          {t("calendar.filters.today")}
        </Button>
        <Button
          onClick={() => setTimeRangeHours(168)}
          size="xs"
          variant="ghost"
          className={cn(
            "rounded-lg px-3 py-1.5 text-sm",
            timeRangeHours === 168
              ? "bg-emerald-600 text-white hover:bg-emerald-600"
              : "bg-zinc-800 text-zinc-400 hover:bg-zinc-700"
          )}
        >
          {t("calendar.filters.week")}
        </Button>
      </div>

      {/* Event Form */}
      {showForm && (
        <div className="rounded-lg box-muted p-6">
          <EventForm onSubmit={handleCreateEvent} onCancel={() => setShowForm(false)} />
        </div>
      )}

      {/* Error Display */}
      {error && (
        <div className="console-panel rounded-lg border border-red-900 bg-red-950/50 p-4">
          <p className="text-red-400">❌ {error}</p>
        </div>
      )}

      {/* Loading State */}
      {loading && !error && (
        <div className="flex items-center justify-center py-12">
          <div className="text-zinc-400">{t("calendar.loading")}</div>
        </div>
      )}

      {/* Calendar View */}
      {!loading && !error && (
        <CalendarView events={events} onRefresh={fetchEvents} />
      )}
    </div>
  );
}
