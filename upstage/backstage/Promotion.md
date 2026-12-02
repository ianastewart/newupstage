This changes the way promotions are promoted.
Add a Published flag and a Promoted flag to productions. These are boolean and the default is False.
The migration should iterate over all productions and if there is an event with Published true it should set the published flag true.
Then the published flag can be removed form the event object.






The Published flag and a Promoted flag are controlled by two switches on the production detail page
- Published is always visible and can be True or False
- Promoted checkbox is  Visible when published is True otherwise is greyed out
if published is changed to False, promoted is also changed to False

Any views that previously relied upon the event published flag should not use the new published flag.

If a production has no events and publish is False:
    it is not shown on any public page with the exception of when there is a forthcoming audition.


if a production has an audition event it is always shown under auditions regardless of publish flag

If promoted is true
    if there is no performance event or there is a performance event with a future date
        the public page is shown in the promotions block
