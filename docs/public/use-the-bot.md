# Use Redstone Squid

Open Discord in a server that has Redstone Squid installed. Type `/help` and
select the bot's command to see what you can do there.

## Find a build

A **build** is a catalogue entry for a redstone design. A **record** can be
held by one or more qualifying builds, such as the smallest 3×3 piston door.

- Run `/builds` to explore the catalogue. If you know a build's ID, pass it
  in the `id` option to open that entry directly.
- Run `/search` to look for something specific. Try `width:5` in the `query`
  field and select `builds` as the scope. Discord suggests filters as you type.
- Run `/records` to browse records and open the builds that hold them.

## Submit a build

1. Run `/submit`. You can leave the command options blank and enter the
   details in the private form.
2. Choose the build kind and fill in the sections. Credit the creators and
   select Java, Bedrock, or both under **Minecraft version**. Add a release
   or range if you know one. Use **Files** to manage attachments. For a door, the opening size and the size of the full mechanism
   are two separate measurements.
3. Open **Preview** to check the build card, then press **Submit draft**. If the form
   flags missing or invalid details, fix them and submit again.

The form saves your answers as you go. To return to an unfinished submission,
open the **Builds** tab of `/account` and press **Open drafts**.

After the bot processes the submission, it assigns a build ID and marks the
build as pending review. You can still edit it while it waits. An approved
build can hold a record if it qualifies.
