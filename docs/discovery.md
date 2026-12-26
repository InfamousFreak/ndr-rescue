# Discovery: Dellivery NDR rescue pilot

## The problem

About 18% of cash-on-delivery (COD) shipments fail on the first attempt. This is an NDR (non-delivery report). A 40-person desk in Gurugram calls customers from a spreadsheet and reaches about 35% of them, often after the courier has already marked the parcel for return. Each return to origin (RTO) costs the brand ₹150 to ₹200 in freight, and brands are leaving over RTO rates.

The problem is **reach and speed** more than persuasion: most customers are never spoken to in time.

## Users

**Customers** (a short message in their language, an easy fix, a way to stop), the **NDR desk** (see every chat, take over hard ones), the **Ops head** (rescues and cost), **brands** (their tone, no promises in their name) and the **TMS team** (at most 30 requests a minute, no double bookings).

## Today and proposed

**Today:** the desk works a spreadsheet, phones each customer, often too late, and notes the result by hand. Unanswered calls are often lost.

**Proposed:** a webhook or poll finds the failed delivery, and the customer gets a chat in their language, targeted within 30 minutes. They choose a new slot, a corrected address, prepaid, return or opt-out. After their yes it is written to the TMS. No reply gets one reminder, then the desk.

## Success metrics

**Business targets (4 weeks, pilot brands)**

| Metric | Definition | Now | Target |
|---|---|---|---|
| RTO rate | Shipments returned / COD shipments sent | 31% | below 24% |
| Re-attempt success | Delivered on the re-attempt / re-attempts booked | not known | above 70% |
| Median time to resolve | Chat opened to outcome written in the TMS | not known | under 2 hours |
| Cost per rescued shipment | Messages + AI / shipments rescued | not known | ₹10 or less |

**Important gap:** the sandbox does not tell us whether a re-attempt was delivered. The console's "rescued" means a re-attempt, address fix or prepaid switch was **booked**, not delivered. Re-attempt success and RTO rate need a delivery status feed from the TMS before the pilot can be judged.

**Week 1, watch daily:** NDRs contacted within 30 minutes; reply rate; share resolved without a person and why others were handed over; wrong bookings (target zero); opt-outs by brand and language; writes still pending after 15 minutes.

## Scope

**In:** all five NDR reasons in English, Hindi, Hinglish and Tamil; the outcomes above; an ops console with filters, takeover, metrics, cost and brand settings; safe writes against a slow, failing, rate-limited TMS.

**Out, and why:**

- **Real WhatsApp:** needs a business account and approved templates. The customer side is a web chat behind a private link.
- **Voice calls:** chat is cheaper. Revisit for people who do not reply.
- **AI-written replies:** a model could promise a discount. Replies are fixed templates; the model only labels intent.
- **Incentives:** ruled out by Ops after a brand billed Dellivery.

## Choices and trade-offs

- **Confirm before every write** (except STOP): one extra message, fewer wrong bookings.
- **Rules first, model second:** cheaper and more private, but unusual phrasing may be asked again.
- **STOP errs towards stopping:** losing one rescue is better than a legal breach.

## Risks

| Risk | What we do | What remains |
|---|---|---|
| Double-booked re-attempt | Fixed key; read before retrying | Relies on the TMS honouring the key |
| Wrong date or address | Customer confirms; pincode checked | People confirm without reading |
| Personal data reaching a model | Address text not sent; phones and names masked | Unusual phrasing can slip through |
| Large NDR waves | Queue under the rate limit | The 30 minute target will be missed |
| Hindi or Tamil wording | Editable templates | Needs native speaker review |
| Messaging after opt-out | Stored by phone, written to TMS | Needs a permanent database |

## Questions for Dellivery

1. Where do delivery results come from, so we can measure success and RTO?
2. Is an opt-out per shipment, per brand or for all of Dellivery? We assume all of Dellivery.
3. Can the rate limit be raised? At 30 a minute, a few hundred NDRs an hour will queue.
4. Which WhatsApp provider and templates should we use?


Sources: Gemini pricing (https://www.promptunit.ai/ai-api-pricing/gemini-3-1-flash-lite), Groq pricing (https://www.morphllm.com/groq-pricing), WhatsApp India rates (https://amomic.in/blog/whatsapp-business-api-pricing-india), USD to INR (https://www.xe.com/en-us/currencyconverter/convert/?Amount=1&From=USD&To=INR)