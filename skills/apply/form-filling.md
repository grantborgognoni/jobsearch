# Filling application forms in the browser

What works, learned from filling real forms with Claude in Chrome. Read it before the first form of a session.

## Before the first form

1. **Load the browser tools in one go**, including `tabs_context_mcp`, `tabs_create_mcp`, `navigate`, `get_page_text`, `find`, `computer`, `form_input`, `file_upload` and `tabs_close_mcp`.
2. **Check whose browser this is.** Call `tabs_context_mcp`, open a new tab, and find the signed-in account. For a Chrome profile signed in to Google, `https://myaccount.google.com/` shows the address. It should match the email in the user's profile. If it shows someone else, such as a work account, or you can't tell, stop and ask the user to connect the right browser profile. Do this once per session, and again if the connected browser changes.
3. **Work only in tabs you created.** Don't type into a tab the user may be using. If you need one of theirs, say what you're about to do first.

## Opening the form

- **Greenhouse:** the form is on the posting page, often below the description. `questions.md` already lists its questions.
- **Lever:** the posting URL plus `/apply`.
- **Ashby:** the posting URL plus `/application`.
- **Workday and other sites with accounts:** the user creates the account and signs in. Then fill. Choose to apply manually rather than autofill from the resume, so every field holds what the packet says. A saved profile prefills old answers: check each prefilled field against the profile.
- **Any other company site:** you may click the one control that opens the application form, such as "Apply for this job".
- **From LinkedIn:** read the company's application link and open it in your tab, rather than clicking LinkedIn's Apply button. Never use Easy Apply.
- **Pick the posting by URL, never by title.** Companies post the same title for several countries and cities.

## Filling fields

- **Text fields:** click the field, then type. `form_input` can report success on a text field and leave it empty.
- **Dropdowns that search as you type** (most modern forms): click the field, type a few letters of the option, then press Tab. When options share text, such as "Male" and "Female", or a "No" that also matches "now" inside a long "Yes" option, open the list, take a screenshot, and click the option.
- **Plain selects** on older forms: click, then type the option's first words.
- **City or location autocomplete:** type the city and region, such as "Columbus, Ohio", wait a moment, and click the matching suggestion. Never type a street address there.
- **Phone with a country picker:** type the country name, then Tab.
- **Resume upload:** use `file_upload` on the hidden file input (find it with `find "file input"`), not the visible Attach button.
- **Checkboxes:** after ticking one, move the mouse away and zoom in to confirm. A box can look ticked under the cursor and not be.
- **Never press Enter or Return in a field.** It submits many forms.
- **Fill by typing and clicking**, not with `javascript_tool`. Script-set values often don't register with the form, and the form can't be checked the way a person would see it.
- **Cookie banners** that cover the form: decline the optional cookies.
- **Forms with several steps:** "Next" or "Continue" between steps is fine. The last step's Submit is the submit, and waits for the user.

## Checking before the hand-over

Read the form with `get_page_text`, which shows dropdown values, and take zoomed screenshots of the text fields. Compare every field with the packet. Fix what's wrong before showing the user.

## Tabs

Closing the first tab of Claude's tab group dissolves the group: the other tabs fall out and can no longer be driven or closed. Close finished tabs newest first, and the first one last, after the last form is done.

## When to stop

A sign-in or account page: ask the user to sign in or create the account, then continue. Never type a password yourself.

A CAPTCHA, an unexpected dialog, the wrong account, a request for payment, or a field asking for a government ID number, tax or bank details: stop, and tell the user what happened.
