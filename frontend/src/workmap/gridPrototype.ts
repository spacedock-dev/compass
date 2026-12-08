import { type ReactNode, createContext } from 'react';
import type { PlanModel } from '../plan/model';
import type { WorkMapItem } from './model';

export interface GridPrototypeProps {
  readonly model: PlanModel;
  readonly filtered: boolean;
  readonly matchesItem: (item: WorkMapItem) => boolean;
  readonly onOpen: (itemId: string, goalKey: string, opener: string) => void;
}

// Storybook supplies the Grid renderer so the dashboard keeps its current view switch.
export const GridPrototype = createContext<((props: GridPrototypeProps) => ReactNode) | null>(null);
