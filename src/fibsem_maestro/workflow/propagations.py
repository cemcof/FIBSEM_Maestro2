# Released under GPL-3.0 License.
# Copyright (c) 2024-2026 CEMCOF

import copy
from dataclasses import replace
from typing import TYPE_CHECKING, Self

from pydantic.dataclasses import dataclass

# Pydantic evaluates PropagationRule's annotations (it is a field of WorkflowState)
from fibsem_maestro.settings.property_names import PropertyNames  # noqa: TC001
from fibsem_maestro.workflow.error import WorkflowError

if TYPE_CHECKING:
    from collections.abc import Collection, Mapping

    from fibsem_maestro.action.action import Action
    from fibsem_maestro.logging.text.text_logger import TextLogger
    from fibsem_maestro.properties.global_properties import GlobalProperties
    from fibsem_maestro.workflow.actions import Actions


@dataclass
class PropagationRule:
    """
    A single propagation rule linking a parent action to its dependents.

    Attributes:
        parent_name: Name of the action that is the source of truth.
        dependent_names: Names of actions that should receive the updated properties.
        props_to_propagate: Names of the microscope properties to propagate.
    """

    parent_name: str
    dependent_names: list[str]
    props_to_propagate: PropertyNames

    def is_complete(self) -> bool:
        """
        Whether the rule has at least one dependent and at least one property.

        Incomplete rules are kept, so that they can be finished later, but they
        propagate nothing.

        Returns:
            True if the rule would propagate something.
        """
        names = self.props_to_propagate
        has_properties = bool(names.microscope or names.electron_beam or names.ion_beam)
        return bool(self.dependent_names) and has_properties


class Propagations:
    """
    Manages property propagation between actions in a workflow.

    After an action executes, its propagation rules determine which
    microscope properties are propagated to which other actions. The timing
    of the update depends on workflow ordering: dependents that have already
    run in the current slice receive the update for the next slice, while
    dependents that haven't run yet receive it for the current slice.
    """

    def __init__(self) -> None:
        self.rules: list[PropagationRule] = []

    @classmethod
    def from_rules(cls, rules: list[PropagationRule]) -> Self:
        propagations = cls()
        propagations.rules = rules
        return propagations

    def register_rule(
        self,
        parent_name: str,
        dependent_names: list[str],
        props_to_propagate: PropertyNames,
    ) -> None:
        """
        Register a propagation rule.

        Names are resolved when the rule is applied, not here.

        Args:
            parent_name: Name of the action whose produced properties propagate.
            dependent_names: Names of the actions that receive them.
            props_to_propagate: Names of the properties to propagate. Each must
                be in the parent's `properties_to_collect`.
        """
        self.rules.append(
            PropagationRule(parent_name, dependent_names, props_to_propagate)
        )

    def propagate(
        self,
        parent: Action,
        produced: GlobalProperties,
        all_actions: Actions,
        text_logger: TextLogger,
    ) -> None:
        """
        Propagate a parent's produced properties to its dependents.

        Dependents that already ran in this slice receive the update for the
        next slice, and the others for the current slice. This follows from
        each dependent's slice counter.

        Args:
            parent: The action that has just produced properties.
            produced: The properties the parent wrote to its next slice.
            all_actions: The ordered list of all actions in the workflow.
            text_logger: Logger for diagnostics.

        Rules without dependents or without properties are skipped.

        Raises:
            WorkflowError: If a dependent is undefined, or a rule propagates a
                property the parent did not produce.
        """
        actions_by_name = {a.name: a for a in all_actions}

        for rule in self.rules:
            if rule.parent_name != parent.name:
                continue

            # an incomplete rule (still being set up in the GUI) propagates nothing
            if not rule.is_complete():
                continue

            try:
                props = produced.select(rule.props_to_propagate)
            except KeyError as e:
                raise WorkflowError(
                    f"Rule propagates {rule.props_to_propagate} from '{parent.name}', "
                    f"but '{parent.name}' did not produce all of them; add them to "
                    "its snapshot of the microscope properties."
                ) from e

            text_logger.debug(
                f"Propagating properties '{rule.props_to_propagate}' "
                f"from '{parent.name}' to its dependents."
            )

            dependents: list[Action] = []
            for name in rule.dependent_names:
                if name not in actions_by_name:
                    raise WorkflowError(f"Dependent action '{name}' is not defined.")
                dependents.append(actions_by_name[name])

            self._propagate_to_dependents(all_actions, dependents, props, text_logger)

    def apply_patches(
        self,
        patches: Mapping[str, GlobalProperties],
        all_actions: Actions,
        text_logger: TextLogger,
    ) -> None:
        """
        Apply explicit property patches to named actions' props files.

        Uses the same slice timing as rule-based propagation: actions that
        already ran this slice are patched for the next slice, the others for
        the current one.

        Args:
            patches: Patches keyed by target action name.
            all_actions: The ordered list of all actions in the workflow.
            text_logger: Logger for diagnostics.

        Raises:
            WorkflowError: If a target action is not defined.
        """
        actions_by_name = {a.name: a for a in all_actions}
        for name, patch in patches.items():
            if name not in actions_by_name:
                raise WorkflowError(f"Patch target '{name}' is not defined.")
            self._propagate_to_dependents(
                all_actions, [actions_by_name[name]], patch, text_logger
            )

    def rename_action(self, old_name: str, new_name: str) -> None:
        """
        Replace an action's name in every rule, as parent and as dependent.

        The rules are edited in place, so references to them stay valid.

        Args:
            old_name: The action's previous name.
            new_name: The action's new name.
        """
        for rule in self.rules:
            if rule.parent_name == old_name:
                rule.parent_name = new_name
            rule.dependent_names[:] = [
                new_name if name == old_name else name for name in rule.dependent_names
            ]

    def copy_rules_from(self, source_name: str, new_parent_name: str) -> None:
        """
        Duplicate every rule whose parent is `source_name`, with a new parent.

        Rules in which `source_name` is a dependent are not copied: the new
        action becomes a source of the same propagations, not a receiver.

        Args:
            source_name: Name of the action whose outgoing rules are copied.
            new_parent_name: Name of the action that becomes the parent of the copies.
        """
        copies = [
            replace(
                rule,
                parent_name=new_parent_name,
                dependent_names=list(rule.dependent_names),
                props_to_propagate=copy.deepcopy(rule.props_to_propagate),
            )
            for rule in self.rules
            if rule.parent_name == source_name
        ]
        self.rules.extend(copies)

    def discard_rules_of(self, names: Collection[str]) -> bool:
        """
        Remove the named actions from every rule.

        Rules whose parent is one of them are deleted; the names are dropped
        from the other rules' dependents (a rule left without dependents stays).

        Args:
            names: Names of the actions to remove from the rules.

        Returns:
            True if any rule changed.
        """
        excluded = set(names)
        kept = [rule for rule in self.rules if rule.parent_name not in excluded]
        changed = len(kept) != len(self.rules)
        self.rules[:] = kept

        for rule in self.rules:
            dependents = [n for n in rule.dependent_names if n not in excluded]
            if len(dependents) != len(rule.dependent_names):
                rule.dependent_names[:] = dependents
                changed = True

        return changed

    def _propagate_to_dependents(
        self,
        all_actions: Actions,
        dependents: list[Action],
        props: GlobalProperties,
        text_logger: TextLogger,
    ) -> None:
        dependent_set = set(dependents)

        # due to the way slice advancing works,
        # properties are automatically written for the correct slice
        for dependent in all_actions:
            if dependent not in dependent_set:
                continue

            text_logger.debug(
                f"Propagating to '{dependent.name}' for slice {dependent.ctx.props_store.slice}."
            )
            original_props = dependent.read_properties()
            # in the forms the dependent stores, which are those it collects
            original_props.apply_patch(props)
            dependent.write_properties(original_props)
