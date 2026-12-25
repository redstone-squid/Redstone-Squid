import * as m from "@/locales/messages.gen";

/** The text a catalogue `DataTable` needs; catalogue tables never group rows. */
export const tableLabels = () => ({
  expand: m.catalogueTableExpand(),
  collapse: m.catalogueTableCollapse(),
  visibility: {
    menu: m.catalogueTableColumns(),
    show: (column: string) => m.catalogueTableShow({ column }),
    hide: (column: string) => m.catalogueTableHide({ column }),
  },
});
