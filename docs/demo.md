# Running a demo session

A one-off copy of the SMS site and the cadet portal for a room of NCOs and
staff to click around in. Everyone types a passcode, picks their own name and
gets their own account. The cadets, stock and records are the made-up ones from
`app/scripts/dev_server.py`; email is off and nothing reaches the real database.

It is the preview stack (README, "Preview stacks") plus one file.

## The people file

`docs/demo-people.example.json` shows the format:

| Field | |
| --- | --- |
| `passcode` | At least 8 characters. Read it out on the night. |
| `people[].first_name`, `last_name` | What they click. No two the same. |
| `people[].rank` | Cadets: `Cpl`, `Sgt`, `FS` or `CWO`. Staff: any. |
| `people[].role` | `nco`, `snco` or `staff`. Decides what they see. |
| `people[].oc` | Optional, staff only: `true` adds the OC's pages. |

**Never commit the real one.** This repository is public and some NCOs are
under 18. `demo-people*.json` is gitignored; in the cluster it belongs in a
Secret. The API gives the names out only for the passcode.

A mistake in the file (a misspelt role, someone listed twice) stops the API
starting, and the log says which entry.

## Trying it locally

From the SMS site's repo, with this one beside it:

```bash
DEMO_PEOPLE_FILE="$PWD/../SMS_Scrapers_API/docs/demo-people.example.json" scripts/preview.sh --reset
```

## In the cluster

The preview chart in k3s-homelab runs one stack as the demo: the one named by
`demo.slug` in `previews/stack/values.yaml` (ADR 0010, "The demo").

1. Label the pull requests `preview`, on all three repos.
2. Make the Secret `demo-people` in the stack's namespace, with the people file
   as `people.json` and a random `auth-secret` for the sites' sessions. No pod
   starts without it, which is what keeps the dev sign-in off the internet.
   After changing it, restart the API.
3. On oracle2, publish the SMS site, the portal and the API (some staff pages
   call it from the browser), through the stack's relay pod:

   ```bash
   sudo tailscale funnel --bg --https=443 http://127.0.0.1:18011
   sudo tailscale funnel --bg --https=8443 http://127.0.0.1:18012
   sudo tailscale funnel --bg --https=10000 http://127.0.0.1:18010
   ```
4. Check that the public dev token is refused, before giving the address out:
   `curl -H 'Authorization: Bearer dev-fake-token' https://<host>:10000/access/me`
   must answer 401. **Never publish a stack without a people file**: it lets
   anyone in as the owner.

The stack has none of the Google, Gmail, Notify, GitHub and AI keys. Those
features say they aren't available, and can't touch anything real. Don't add
them.

To start again from clean data, restart the API's pod (locally, start with
`--reset`). Afterwards, run `sudo tailscale funnel reset` on oracle2, clear
`demo.slug` and remove the labels, which deletes the stack and the Secret.

## What's blocked

Saving a Bader login and the Volunteer Portal sync are refused, as either would
bring real cadets in. Ask people not to type real bank details or passwords:
the demo's encryption key is in this repository.
