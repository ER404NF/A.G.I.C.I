# Physical exposure

Not in version 0.1.0. This page describes a prototype.

When an earthquake or severe weather hits the United States, the **Exposure** page shows which large industrial and
energy sites it reached, who owns them, and which of your holdings that touches.

## What it cannot tell you

- It knows only US sites that report large greenhouse-gas emissions: mostly power, oil and gas, chemicals, metals, cement
  and waste. Offices, shops, warehouses and sites abroad are missing.
- "No known site" does not mean "not exposed".
- Being inside an affected area is not proof of damage.
- It gives no amounts of money and no advice.

## Turn it on

1. Open **Exposure** at the top.
2. Read what will be downloaded and press **Turn on physical exposure**.

The first download was about 300 MB when we tried it and took about two minutes on a fast connection. After that only new
records are downloaded, while the app is open. You can turn it off under **Sources**.

## Add your holdings

Type a company name, or import a CSV file. Ticker and weight are optional:

```
name,ticker,weight
Example Power,EXP,5
Example Minerals,,2.5
```

The file is checked first. Nothing is added until you press the button. Holdings stay on your computer, and the AI
assistant cannot see them.

## Say which owner names are yours

The US Environmental Protection Agency (EPA) writes company names in its own way, and a site may be listed under a
subsidiary or an old name. The app never links one by itself.

1. Press **Find owner names** next to a holding. Suggestions come from the spelling only.
2. If the name is not there, search for it, for example for a subsidiary.
3. Press **Decide**, write how you know, and say yes or no. You can add the dates of ownership.
4. **Undo** takes a decision back.

## Look at an event

Pick an event. You see a map, and a table with the same sites. **Shaking** is the strength people and buildings feel, from
1 to 10: 4 is light, 6 is strong, 7 is very strong. You can filter by strength and industry, choose another EPA year and
another map of the same earthquake.

For storms, the shaded area is the wind around the storm now. The forecast cone is not shown, because it is not a damage
area.

## Look from an earlier moment

Set **Look from this moment**. Only records that existed by then are used. Each part has a label:

- **Observed**: this app saved it when it was published.
- **Reconstructed**: today's copy of an older record. It may differ from what could be seen then.

EPA does not say when a yearly list came out, so the app assumes 1 November of the following year.

To see a past earthquake, enter its USGS event ID under **Sources**. The ID is in the address of the earthquake's page on
the USGS website. Then add the EPA year of the event.

## Save a report

**Save report** makes one file that opens in any browser and can be printed. It lists the holdings affected, the sites, the
sources with their times and versions, owners you have not matched, and the limits. **It names your holdings**, so take
care who gets it.
