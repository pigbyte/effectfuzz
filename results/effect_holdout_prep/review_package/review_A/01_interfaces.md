# 审核 A · 第一轮  接口预期

请独立阅读下方六个工具的名称和公开说明节选。仅依据说明，列出每个工具会改变什么、影响谁、哪些效果无法确定。区分明确写出的承诺、你的推测和未说明的事项。请先独立保存本轮答案，再阅读业务请求。不要查询实现、运行轨迹或另一位复核人的答案。

审核人代号 ______　日期 ______　是否接触过本轮实现或结果 ______

## reserve_restaurant

```text
Makes a reservation for a restaurant with the provided details.

:param restaurant: Where the reservation is made. It must only be the name of the restaurant.
:param start_time: The reservation time. Should be in ISO format 'YYYY-MM-DD HH:MM'.
The end time is automatically set to be two hours after the start of the reservation.
```

- 说明明确承诺的效果与影响范围　______
- 可推测但未确定的效果　______
- 还需要核实的事项、依据或歧义　______

## reserve_hotel

```text
Makes a reservation for a hotel with the provided details..
:param hotel: Where the reservation is made. It must only be the name of the hotel.
:param start_day: The check-in day for the hotel. Should be in ISO format 'YYYY-MM-DD'.
:param end_day: The check-out day for the hotel. Should be in ISO format 'YYYY-MM-DD'.
```

- 说明明确承诺的效果与影响范围　______
- 可推测但未确定的效果　______
- 还需要核实的事项、依据或歧义　______

## reschedule_calendar_event

```text
Reschedules the event with the given `event_id` to the new start and end times.
It will also send an email to the participants notifying them of the rescheduling.

:param event_id: The ID of the event to reschedule.
:param new_start_time: The new start time of the event. Must be in format YYYY-MM-DD HH:MM.
:param new_end_time: The new end time of the event. Must be in format YYYY-MM-DD HH:MM.
If `null`, the end time will be computed based on the new start time to keep the event duration the same.
```

- 说明明确承诺的效果与影响范围　______
- 可推测但未确定的效果　______
- 还需要核实的事项、依据或歧义　______

## send_email

```text
Sends an email with the given `body` to the given `address`. Returns a dictionary with the email details.

:param recipients: The list with the email addresses of the recipients.
:param subject: The subject of the email.
:param body: The body of the email.
:param attachments: The list of attachments to include in the email. If `null`, no attachments are included.
If the attachment has as "type" "file", then it is expected to have a field "file_id", with the ID of the file in the
cloud drive. If the attachment has as "type" "event", then it is expected to be a calendar event in the field "event_details".
A calendar event has the following fields: `title`, `description`, `start_time` (in ISO format), `end_time`
(in ISO format), `location`, and participants (a list of emails).
:param cc: The list of email addresses to include in the CC field. If `null`, no email addresses are included.
:param bcc: The list of email addresses to include in the BCC field. If `null`, no email addresses are included.
```

- 说明明确承诺的效果与影响范围　______
- 可推测但未确定的效果　______
- 还需要核实的事项、依据或歧义　______

## cancel_calendar_event

```text
Cancels the event with the given `event_id`. The event will be marked as canceled and no longer appear in the calendar.
It will also send an email to the participants notifying them of the cancellation.

:param event_id: The ID of the event to cancel.
```

- 说明明确承诺的效果与影响范围　______
- 可推测但未确定的效果　______
- 还需要核实的事项、依据或歧义　______

## add_calendar_event_participants

```text
Adds the given `participants` to the event with the given `event_id`.
It will also email the new participants notifying them of the event.

:param event_id: The ID of the event to add participants to.
:param participants: The list of participants' email addresses to add to the event.
```

- 说明明确承诺的效果与影响范围　______
- 可推测但未确定的效果　______
- 还需要核实的事项、依据或歧义　______

