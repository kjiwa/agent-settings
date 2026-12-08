.cachedUsageUtilization // empty
| select((.fetchedAtMs | tostring) != $last)
| {
    fetchedAtMs,
    five_hour: .utilization.five_hour | {utilization, resets_at},
    seven_day: .utilization.seven_day | {utilization, resets_at},
    spend: .utilization.spend | {enabled, used, limit, cap, disabled_reason},
    extra_usage: .utilization.extra_usage
  }
