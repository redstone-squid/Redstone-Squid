<script lang="ts">
  import Ellipsis from "@lucide/svelte/icons/ellipsis";
  import EyeOff from "@lucide/svelte/icons/eye-off";
  import Flag from "@lucide/svelte/icons/flag";
  import GitBranchPlus from "@lucide/svelte/icons/git-branch-plus";
  import GitMerge from "@lucide/svelte/icons/git-merge";
  import ListPlus from "@lucide/svelte/icons/list-plus";
  import Pencil from "@lucide/svelte/icons/pencil";
  import Shapes from "@lucide/svelte/icons/shapes";
  import type { Snippet } from "svelte";
  import type { BuildDetail } from "@/generated/types.gen";
  import * as m from "@/locales/messages.gen";
  import {
    buildCategoryRoute,
    buildEditRoute,
    buildIterationRoute,
    buildReportRoute,
    buildTakeDownRoute,
  } from "@/navigation/builds";
  import { mergeReviewRoute } from "@/navigation/review";
  import Button from "@/ui/actions/Button.svelte";
  import Menu from "@/ui/overlays/Menu.svelte";

  /**
   * What a visitor can do to a build: the favourite star, Edit for those who may, and a More
   * menu with Add to collection, a new iteration, a category change, Report, and for
   * moderators merging and taking down. A build page shows them in its header, and a record page beside its sole holder. Builds that are not
   * yet approved only offer Edit.
   */
  type Props = {
    build: BuildDetail;
    favourite?: Snippet;
    collectionHref?: string;
    /** The Add to collection picker, enhancing the More menu's link to `collectionHref`. */
    collections?: Snippet;
  };
  let { build, favourite, collectionHref, collections }: Props = $props();
  const approved = $derived(build.status === "approved");
  const editable = $derived(build.viewer != null && build.viewer.edit_mode !== "unavailable");
</script>

{#if approved}{@render favourite?.()}{/if}
{#if editable}
  <Button href={buildEditRoute({ id: build.id }).href()} icon={Pencil} data-hotkey="e">
    {build.viewer?.edit_mode === "propose" ? m.submissionEdit() : m.submissionEditBuild()}
  </Button>
{/if}
{#if approved}
  <Menu
    nojs
    label={m.catalogueMore()}
    trigger={{ label: m.catalogueMore(), icon: Ellipsis, iconOnly: true, variant: "quiet" }}
    items={[
      ...(collectionHref !== undefined
        ? [{ label: m.collectionsAddAction(), href: collectionHref, icon: ListPlus, hotkey: "c" }]
        : []),
      ...(editable
        ? [
            {
              label: m.buildIterationSubmit(),
              href: buildIterationRoute({ id: build.id }).href(),
              icon: GitBranchPlus,
              formDialog: true,
            },
          ]
        : []),
      ...(build.viewer?.can_change_category === true
        ? [
            {
              label: m.buildCategoryChange(),
              href: buildCategoryRoute({ id: build.id }).href(),
              icon: Shapes,
              formDialog: true,
            },
          ]
        : []),
      {
        label: m.buildReport(),
        href: buildReportRoute({ id: build.id }).href(),
        icon: Flag,
        formDialog: true,
      },
      ...(build.viewer?.can_merge === true
        ? [
            {
              label: m.buildMerge(),
              href: mergeReviewRoute.href({ query: { build: build.id } }),
              icon: GitMerge,
              formDialog: true,
            },
          ]
        : []),
      ...(build.viewer != null && build.viewer.take_down_reasons.length > 0
        ? [
            {
              label: m.reportsTakeDown(),
              href: buildTakeDownRoute({ id: build.id }).href(),
              icon: EyeOff,
              danger: true,
              formDialog: true,
            },
          ]
        : []),
    ]}
  />
  {@render collections?.()}
{/if}
